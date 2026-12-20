#!/usr/bin/env bash
# Build a dupe with Codex as the writer, on your own Codex login; no API key. Run from anywhere (on Windows: in Git Bash):
#   bash scripts/build_with_codex.sh listmonk [options of `dupe build`, e.g. --run builds/second-try]
#   MODEL=<name> EFFORT=xhigh bash scripts/build_with_codex.sh listmonk     # default: the model Codex uses by itself, high effort
# Stopped (a usage limit, a closed laptop)? Run it again: it goes on where it was.
#
# Codex gets the task and six tools that open only the writer's folder. Its shell, web search and plugins are switched off,
# so it cannot look at the hidden tests, the exam or the app's source code.
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd -W 2>/dev/null || pwd)   # Codex on Windows needs a Windows path
APP=${1:?usage: bash scripts/build_with_codex.sh <app> [options of dupe build]}; shift
RUN=builds/$APP
ARGS=("$@")
for ((i = 0; i < ${#ARGS[@]}; i++)); do
  [ "${ARGS[i]}" = "--run" ] && RUN=${ARGS[i + 1]}
done
command -v codex >/dev/null || { echo "Codex is not installed: https://developers.openai.com/codex/cli"; exit 1; }

dupe() { docker compose -f docker-compose.dev.yml run --rm -T dupe "$@" </dev/null; }
EMPTY=$(mktemp -d)                  # Codex starts in an empty folder
trap 'rmdir "$EMPTY" 2>/dev/null; docker compose -f docker-compose.dev.yml stop judge >/dev/null 2>&1' EXIT

OFF=()
for f in shell_tool unified_exec apps plugins multi_agent browser_use browser_use_external computer_use image_generation hooks goals view_image; do
  OFF+=(--disable "$f")
done
MORE=(-c "model_reasoning_effort=\"${EFFORT:-high}\"")
[ -n "${MODEL:-}" ] && MORE+=(-m "$MODEL")

dupe build "$APP" "${ARGS[@]}"; code=$?
while [ $code -eq 3 ]; do
  codex exec --ignore-user-config --skip-git-repo-check -s read-only -C "$EMPTY" "${OFF[@]}" \
    -c 'web_search="disabled"' -c 'tool_output_token_limit=20000' \
    -c 'mcp_servers.dupe.command="docker"' \
    -c "mcp_servers.dupe.args=[\"compose\",\"-f\",\"$ROOT/docker-compose.dev.yml\",\"run\",\"--rm\",\"-T\",\"dupe\",\"build-tools\",\"$RUN\"]" \
    -c 'mcp_servers.dupe.startup_timeout_sec=180' -c 'mcp_servers.dupe.tool_timeout_sec=1500' \
    -c 'mcp_servers.dupe.default_tools_approval_mode="approve"' -c 'mcp_servers.dupe.required=true' \
    ${CODEX_OPTIONS:-} "${MORE[@]}" - <"$RUN/prompt.md" \
    || { echo "Codex stopped before it was done. Run this again to go on."; exit 1; }
  dupe build "$APP" "${ARGS[@]}" --written; code=$?
done
exit $code
