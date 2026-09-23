#!/usr/bin/env bash
# The tuning evaluator (spec §5): build the prompt for one run, send it to the
# LLM backend named by $LLM, validate and apply the reply.
#
# Usage:  LLM=tune/llm/pi.sh MODEL=... tune/evaluate.sh <run_dir>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
run_dir="$(cd "$1" && pwd)"
: "${LLM:?LLM must name a backend script, e.g. tune/llm/pi.sh}"

export PROPOSED_BY="$(basename "$LLM" .sh):${MODEL:-default}"
uv run --quiet --project "$here" python "$here/build_prompt.py" "$run_dir" \
    | "$LLM" \
    | uv run --quiet --project "$here" python "$here/apply_response.py" "$run_dir"
