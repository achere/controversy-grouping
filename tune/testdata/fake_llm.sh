#!/usr/bin/env bash
# Test double for an LLM backend: swallow the prompt, print $FAKE_LLM_REPLY.
cat >/dev/null
printf '%s' "${FAKE_LLM_REPLY:-}"
