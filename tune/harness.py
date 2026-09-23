"""Parameter-tuning harness (spec §6). Watches <session>/params/, runs the
pipeline for each new parameter set, scores it against the curated grouping,
and spawns the evaluator in the background. Stops on STOP, budget or
convergence; then writes best.json and report.md.

Usage (from the repo root):
    TUNING_DATABASE_URL=... uv run --project tune python tune/harness.py tuning/<session>
"""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import score as sc
import session as s

REPO = Path(__file__).resolve().parent.parent
TUNE = Path(__file__).resolve().parent
POLL_S = 2.0


def _evaluator_env(cfg):
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env.update({k: str(v) for k, v in cfg["evaluator"].get("env", {}).items()})
    return env


class Evaluator:
    """The background evaluator process for one run, with a single retry."""

    def __init__(self, session, cfg, n):
        self.session, self.cfg, self.n = session, cfg, n
        self.attempts, self.proc, self.log, self.reason = 0, None, None, ""
        self._start(None)

    def _start(self, retry_reason):
        self.attempts += 1
        env = _evaluator_env(self.cfg)
        env.pop("EVALUATOR_RETRY_REASON", None)
        if retry_reason:
            env["EVALUATOR_RETRY_REASON"] = retry_reason
        rd = s.run_dir(self.session, self.n)
        self.log = open(rd / "evaluator.log", "a")
        self.log.write(f"--- attempt {self.attempts} ---\n")
        self.log.flush()
        self.proc = subprocess.Popen([*self.cfg["evaluator"]["cmd"], str(rd)], cwd=REPO, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        self.started = time.monotonic()

    def poll(self):
        """'running', 'done', or 'failed' once the retry is used up."""
        code = self.proc.poll()
        timeout = self.cfg["evaluator"].get("timeout_s", 600)
        if code is None:
            if time.monotonic() - self.started < timeout:
                return "running"
            self.kill()
            reason = f"evaluator timed out after {timeout}s"
        elif code == 0:
            self.log.close()
            return "done"
        else:
            err = s.run_dir(self.session, self.n) / "evaluator_error.txt"
            reason = (err.read_text().splitlines() or [""])[0] if err.exists() else f"evaluator exited with code {code}"
        self.log.close()
        if self.attempts >= 2:
            self.reason = reason
            return "failed"
        self._start(reason)
        return "running"

    def kill(self):
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                # macOS: EPERM while the group's leader is mid-exit (e.g. it
                # just wrote STOP). Fall back to the leader itself.
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
            self.proc.wait()
        if not self.log.closed:
            self.log.close()


class Harness:
    def __init__(self, session, pipeline, poll_s=POLL_S):
        """pipeline(env, run_dir) -> {controversy_id: cluster_id | None} runs one
        parameter set; injected so the loop is testable without a database."""
        self.session = Path(session)
        self.cfg = s.load_config(self.session)
        self.curated = sc.read_curated(s.curated_path(self.session, self.cfg))
        self.pipeline, self.poll_s = pipeline, poll_s
        self.evaluator = None
        self.spawned_for = set()
        self._lock = None

    def lock(self):
        """One harness per session: two would race on params/ and on the
        single-tenant tuning DB."""
        f = open(self.session / ".lock", "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.close()
            raise RuntimeError(f"another harness is running on {self.session}") from None
        self._lock = f

    def unlock(self):
        if self._lock:
            fcntl.flock(self._lock, fcntl.LOCK_UN)
            self._lock.close()
            self._lock = None

    # --- one run ---------------------------------------------------------

    def run_one(self, n):
        rd = s.run_dir(self.session, n)
        rd.mkdir(parents=True, exist_ok=True)
        try:
            raw = json.loads(s.params_path(self.session, n).read_text())
            if not isinstance(raw, dict):
                raise s.ParamError("params file is not a JSON object")
            tuned = s.validate_params(raw, self.cfg)
        except (json.JSONDecodeError, s.ParamError) as e:
            s.atomic_write(rd / "failed.txt", f"invalid params: {e}\n")
            return
        dup = s.find_duplicate(self.session, tuned, self.cfg, before=n)
        if dup is not None:
            s.atomic_write(rd / "failed.txt", f"duplicate of run {dup:04d}\n")
            return
        env = s.effective_env(tuned, self.cfg)
        print(f"run {n:04d}: {env}", flush=True)
        try:
            predicted = self.pipeline(env, rd)
        except s.PipelineError as e:
            s.atomic_write(rd / "failed.txt", f"pipeline failed: {e}\n")
            return
        sc.write_clusters(rd / "clusters.csv", predicted)
        metrics = sc.score(self.curated, predicted, self.cfg["max_over_merged_pairs"])
        s.atomic_write(rd / "metrics.json", json.dumps({"run": n, "params": env, **metrics}, indent=2) + "\n")
        print(f"run {n:04d}: precision {metrics['precision']:.4f} recall {metrics['recall']:.4f} "
              f"over-merged {metrics['over_merged_pairs']}", flush=True)

    # --- loop ------------------------------------------------------------

    def _pending(self):
        return next((n for n in s.list_params(self.session) if s.run_status(self.session, n) == "pending"), None)

    def _stop(self, reason):
        s.atomic_write(self.session / "STOP", reason + "\n")

    def _spawn(self, n):
        if self.evaluator:
            self.evaluator.kill()
        self.spawned_for.add(n)
        self.evaluator = Evaluator(self.session, self.cfg, n)

    def step(self):
        """One iteration; False once the session has finished."""
        if (self.session / "STOP").exists():
            self.finish()
            return False
        n = self._pending()
        if n is not None:
            if self.evaluator:
                # A newer params file (e.g. hand-dropped) supersedes whatever
                # the running evaluator would propose; kill it before the run,
                # which can take minutes.
                self.evaluator.kill()
                self.evaluator = None
            self.run_one(n)
            reason = s.stop_reason(s.history(self.session), self.cfg)
            if reason:
                self._stop(reason)
            elif self._pending() is None:
                self._spawn(n)
            return True
        if self.evaluator:
            state = self.evaluator.poll()
            if state == "failed":
                self._stop(f"evaluator failed twice on run {self.evaluator.n:04d}: {self.evaluator.reason}")
            if state != "running":
                self.evaluator = None
            return True
        runs = s.list_params(self.session)
        if not runs:
            return True                        # waiting for the seed params file
        latest = runs[-1]
        if latest in self.spawned_for:
            self._stop(f"evaluator for run {latest:04d} exited without writing params or STOP")
        else:
            self._spawn(latest)                # resume: latest run has no successor
        return True

    def run(self):
        self.lock()
        try:
            while self.step():
                time.sleep(self.poll_s)
        finally:
            # Ctrl-C, SIGTERM or a crash: the evaluator runs in its own session
            # and would otherwise outlive us as a second writer.
            if self.evaluator:
                self.evaluator.kill()
            self.unlock()

    def finish(self):
        if self.evaluator:
            self.evaluator.kill()
            self.evaluator = None
        rows = s.history(self.session)
        best = s.best_run(rows)
        stop = (self.session / "STOP").read_text().strip()
        s.atomic_write(self.session / "best.json", json.dumps({
            "stop_reason": stop,
            "best": None if best is None else {
                "run": best["run"], "params": best["metrics"]["params"],
                **{k: best["metrics"][k] for k in ("precision", "recall", "over_merged_pairs")}},
        }, indent=2) + "\n")
        print(f"stopped: {stop}", flush=True)
        r = subprocess.run([sys.executable, str(TUNE / "summarize.py"), str(self.session)],
                           cwd=REPO, env=_evaluator_env(self.cfg))
        if r.returncode != 0:
            print("summarize.py failed; best.json is still valid", file=sys.stderr)


def main():
    import pipeline
    import tuning_db

    if len(sys.argv) != 2:
        sys.exit("usage: harness.py <session_dir>")
    session = Path(sys.argv[1]).resolve()
    cfg = s.load_config(session)
    url = os.environ.get(cfg["tuning_database_url_env"])
    if not url:
        sys.exit(f"{cfg['tuning_database_url_env']} is required")
    try:
        tuning_db.preflight(url, cfg["bg_rmpm_id"])
    except tuning_db.PreflightError as e:
        sys.exit(f"preflight: {e}")
    texts = session / s.TEXTS
    if not texts.exists():
        tuning_db.snapshot_texts(url, cfg["bg_rmpm_id"], texts)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))   # run() cleans up on SystemExit
    managed = {*cfg["bounds"], *cfg["fixed"]}
    Harness(session, pipeline.make_pipeline(url, cfg["bg_rmpm_id"], managed)).run()


if __name__ == "__main__":
    main()
