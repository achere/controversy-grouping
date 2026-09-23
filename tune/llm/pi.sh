#!/usr/bin/env bash
# Headless pi backend: prompt on stdin, reply on stdout. No tools, no session,
# no context files, skills, extensions or prompt templates; run from an empty
# directory so no project AGENTS.md/CLAUDE.md is picked up.
set -euo pipefail
: "${MODEL:?MODEL is required}"
: "${PROVIDER:?PROVIDER is required}"
prompt="$(cat)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
pi -p --provider "$PROVIDER" --model "$MODEL" \
    --no-tools --no-session --no-context-files --no-skills --no-extensions \
    --no-prompt-templates --no-themes --offline \
    --system-prompt "You are a careful evaluator. Follow the instructions in the user message exactly and reply with only what it asks for." \
    -- "$prompt"
