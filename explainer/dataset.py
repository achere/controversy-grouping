"""A dataset is one folder under explainer/datasets/: selection.json, demo.json
and out/ (spec 2026-12-03 §2). Its name also names its scratch schema, so it
is limited to characters that are safe in a Postgres identifier."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "datasets"
_NAME = re.compile(r"[a-z0-9_]+")


def _checked(name):
    if not _NAME.fullmatch(name or ""):
        raise ValueError(f"dataset name {name!r} must match [a-z0-9_]+")
    return name


def folder(name):
    return ROOT / _checked(name)


def scratch_schema(name):
    """The schema that holds a postgres dataset's scratch tables."""
    return "explainer_" + _checked(name)
