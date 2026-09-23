"""The real pipeline runner for the harness: reset the tuning DB, run the graph
and cluster stages with the run's env, export the assignment. Invocation
mirrors scripts/run_incremental.sh."""
import os
import subprocess
import time
from pathlib import Path

import tuning_db
from session import PipelineError

REPO = Path(__file__).resolve().parent.parent
STAGES = [
    (["go", "run", "./cmd/ingest", "-stage=graph"], REPO / "ingest"),
    (["uv", "run", "python", "cluster.py"], REPO / "cluster"),
]
TAIL_LINES = 20


def pipeline_env(base, env, url, managed):
    """Env for a pipeline subprocess. Knobs the session manages are dropped from
    the inherited env first, so a stray `export KNN_K=…` in the operator's shell
    can't leak into a run that means "pipeline default". DATABASE_URL is always
    the tuning DB; VIRTUAL_ENV is dropped so cluster/ uses its own venv."""
    out = {k: v for k, v in base.items()
           if k not in managed and k not in ("DATABASE_URL", "VIRTUAL_ENV")}
    out.update(env)
    out["DATABASE_URL"] = url
    return out


def seconds_until_fresh_run_id(max_run_id, now):
    """How long to wait before starting ingest. ingest mints run_id as
    time.Now().Unix(), so a stage started in the same second as the newest
    pipeline_runs row (prepare.sh's embed, or a fast previous run) collides on
    the primary key."""
    if max_run_id is None:
        return 0
    return max(0, max_run_id + 1 - now)


def make_pipeline(url, bg, managed):
    def run(env, rd):
        max_run_id = tuning_db.reset(url, bg)
        time.sleep(seconds_until_fresh_run_id(max_run_id, time.time()))
        full = pipeline_env(os.environ, env, url, managed)
        log_path = rd / "pipeline.log"
        with open(log_path, "w") as log:
            for cmd, cwd in STAGES:
                log.write(f"$ (cd {cwd.relative_to(REPO)} && {' '.join(cmd)})\n")
                log.flush()
                code = subprocess.run(cmd, cwd=cwd, env=full, stdout=log, stderr=subprocess.STDOUT).returncode
                if code != 0:
                    log.flush()
                    tail = "\n".join(log_path.read_text().splitlines()[-TAIL_LINES:])
                    raise PipelineError(f"{' '.join(cmd)} exited {code}; last lines:\n{tail}")
        return tuning_db.export_clusters(url, bg)
    return run
