#!/usr/bin/env bash
# Headless Claude backend: prompt on stdin, reply on stdout. Isolated from the
# operator's CLAUDE.md, hooks, skills, plugins and MCP servers: --safe-mode,
# no tools, an explicit system prompt, run from an empty directory. (--bare is
# avoided: it skips keychain reads, which breaks OAuth logins.)
set -euo pipefail
: "${MODEL:?MODEL is required}"
prompt="$(cat)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
printf '%s' "$prompt" | claude -p --model "$MODEL" --output-format text \
    --tools "" --safe-mode --strict-mcp-config --no-session-persistence \
    --system-prompt "You are a careful evaluator. Follow the instructions in the user message exactly and reply with only what it asks for."
