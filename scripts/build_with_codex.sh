#!/usr/bin/env bash
# Build a dupe with Codex as the writer:  bash scripts/build_with_codex.sh listmonk     (more in build_with_agent.sh)
exec bash "$(dirname "$0")/build_with_agent.sh" codex "$@"
