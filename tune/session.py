"""Session-directory helpers shared by the harness, the evaluator and the
summariser. The session directory is the whole interface between them — see
spec §2 (docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md).
Standard library only.
"""
import json
import os
import re
import tempfile
from pathlib import Path

DEFAULTS = {
    "max_over_merged_pairs": 0,
    "max_runs": 40,
    "fixed": {},
    "review_cap": 20,
    "tuning_database_url_env": "TUNING_DATABASE_URL",
}
DEFAULT_OBJECTIVE = {"epsilon": 0.005, "patience": 5}
PARAM_FILE = re.compile(r"^(\d{4})\.json$")
REVIEWS = "reviews.jsonl"
TEXTS = "controversies.jsonl"


class ConfigError(ValueError):
    pass


class ParamError(ValueError):
    pass


class PipelineError(RuntimeError):
    pass


# --- config and params -------------------------------------------------------

def load_config(session):
    raw = json.loads((Path(session) / "config.json").read_text())
    cfg = {**DEFAULTS, **raw}
    cfg["objective"] = {**DEFAULT_OBJECTIVE, **raw.get("objective", {})}
    for key in ("curated_csv", "bg_rmpm_id", "bounds", "evaluator"):
        if key not in cfg:
            raise ConfigError(f"config.json: missing {key!r}")
    for name, b in cfg["bounds"].items():
        if b.get("type") not in ("int", "float") or "min" not in b or "max" not in b:
            raise ConfigError(f"bounds.{name}: needs type (int|float), min and max")
        if name in cfg["fixed"]:
            raise ConfigError(f"{name} is both tunable (bounds) and fixed")
    if not cfg["evaluator"].get("cmd"):
        raise ConfigError("config.json: evaluator.cmd is required")
    return cfg


def curated_path(session, cfg):
    p = Path(cfg["curated_csv"])
    return p if p.is_absolute() else Path(session) / p


def validate_params(params, cfg):
    """The UPPER_CASE (env var) keys of a params file, checked against bounds and
    typed. Other keys are metadata and ignored. Raises ParamError."""
    out = {}
    for key, value in params.items():
        if not key.isupper():
            continue
        if key in cfg["fixed"]:
            raise ParamError(f"{key} is fixed at {cfg['fixed'][key]!r} and cannot be tuned")
        b = cfg["bounds"].get(key)
        if b is None:
            raise ParamError(f"{key} is not a tunable parameter (tunable: {', '.join(sorted(cfg['bounds']))})")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ParamError(f"{key}={value!r} is not a number")
        if b["type"] == "int":
            if isinstance(value, float) and not value.is_integer():
                raise ParamError(f"{key}={value!r} must be an integer")
            value = int(value)
        else:
            value = float(value)
        if not b["min"] <= value <= b["max"]:
            raise ParamError(f"{key}={value} is outside [{b['min']}, {b['max']}]")
        out[key] = value
    return out


def effective_env(tuned, cfg):
    """Env vars a run sets: fixed values plus the tuned ones, as strings."""
    return {k: str(v) for k, v in {**cfg["fixed"], **tuned}.items()}


# --- files -------------------------------------------------------------------

def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def write_new_params(session, params):
    """Create the next params file without ever overwriting one: two writers
    (evaluator, human) may pick the same number, so the file is linked into
    place exclusively and the number bumped on collision. Returns its number."""
    d = Path(session) / "params"
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".new-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(params, indent=2) + "\n")
        while True:
            n = next_param_number(session)
            try:
                os.link(tmp, params_path(session, n))
                return n
            except FileExistsError:
                continue
    finally:
        os.unlink(tmp)


def read_json(path):
    return json.loads(Path(path).read_text())


def params_path(session, n):
    return Path(session) / "params" / f"{n:04d}.json"


def run_dir(session, n):
    return Path(session) / "runs" / f"{n:04d}"


def list_params(session):
    d = Path(session) / "params"
    if not d.is_dir():
        return []
    return sorted(int(m.group(1)) for p in d.iterdir() if (m := PARAM_FILE.match(p.name)))


def next_param_number(session):
    return max(list_params(session), default=0) + 1


def read_params_safe(session, n):
    """The params file as a dict, or {} if it is not a JSON object."""
    try:
        raw = read_json(params_path(session, n))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def run_status(session, n):
    rd = run_dir(session, n)
    if (rd / "metrics.json").exists():
        return "scored"
    if (rd / "failed.txt").exists():
        return "failed"
    return "pending"


def history(session):
    rows = []
    for n in list_params(session):
        status = run_status(session, n)
        if status == "pending":
            continue
        row = {"run": n, "params": read_params_safe(session, n), "status": status}
        if status == "scored":
            row["metrics"] = read_json(run_dir(session, n) / "metrics.json")
        else:
            row["failed"] = (run_dir(session, n) / "failed.txt").read_text().strip()
        rows.append(row)
    return rows


def find_duplicate(session, tuned, cfg, before=None):
    """Number of an existing params file with the same effective env, if any.
    `before` limits the search to files numbered below it."""
    target = effective_env(tuned, cfg)
    for n in list_params(session):
        if before is not None and n >= before:
            break
        try:
            other = validate_params(read_params_safe(session, n), cfg)
        except ParamError:
            continue
        if effective_env(other, cfg) == target:
            return n
    return None


# --- reviews -----------------------------------------------------------------

def load_reviews(session):
    path = Path(session) / REVIEWS
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                out.setdefault(r["key"], r)
    return out


def append_reviews(session, records):
    if not records:
        return
    with open(Path(session) / REVIEWS, "a") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def new_items(session, n, cap):
    """This run's disagreement items not yet reviewed, largest first, capped."""
    metrics = read_json(run_dir(session, n) / "metrics.json")
    reviewed = load_reviews(session)
    return [i for i in metrics["items"] if i["key"] not in reviewed][:cap]


def item_ids(item):
    if item["kind"] == "over_merge":
        return sorted(c for ids in item["groups"].values() for c in ids)
    return sorted(c for ids in item["clusters"] for c in ids)


# --- stop rules and best run ---------------------------------------------------

def best_run(rows):
    feasible = [r for r in rows if r["status"] == "scored" and r["metrics"]["feasible"]]
    if not feasible:
        return None
    return min(feasible, key=lambda r: (-r["metrics"]["recall"], r["metrics"]["over_merged_pairs"], r["run"]))


def runs_since_improvement(rows, epsilon):
    """Runs since best feasible recall last improved by more than epsilon; None
    until the first feasible run (patience doesn't count before then)."""
    best, since = None, None
    for r in rows:
        m = r.get("metrics")
        if m and m["feasible"] and (best is None or m["recall"] > best + epsilon):
            best, since = m["recall"], 0
        elif since is not None:
            since += 1
    return since


def stop_reason(rows, cfg):
    if len(rows) >= cfg["max_runs"]:
        return f"budget: {len(rows)} runs reached max_runs={cfg['max_runs']}"
    eps, patience = cfg["objective"]["epsilon"], cfg["objective"]["patience"]
    since = runs_since_improvement(rows, eps)
    if since is not None and since >= patience:
        return f"converged: best feasible recall has not improved by more than {eps} in {since} runs"
    return None


# --- rendering ---------------------------------------------------------------

def history_table(rows, cfg):
    knobs = sorted(cfg["bounds"])
    head = ["run", *knobs, "precision", "recall", "over-merged pairs", "feasible"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        vals = [f"{r['run']:04d}", *(str(r["params"].get(k, "default")) for k in knobs)]
        if r["status"] == "scored":
            m = r["metrics"]
            vals += [f"{m['precision']:.4f}", f"{m['recall']:.4f}", str(m["over_merged_pairs"]),
                     "yes" if m["feasible"] else "no"]
        else:
            first = (r["failed"].splitlines() or [""])[0][:80]
            vals += ["—", "—", "—", f"failed: {first}"]
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines)


def load_texts(session):
    """controversy id -> {"title", "body"} from the harness's snapshot."""
    path = Path(session) / TEXTS
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["id"]] = {"title": r["title"], "body": r["body"]}
    return out
