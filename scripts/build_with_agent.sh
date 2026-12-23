#!/usr/bin/env bash
# Build a dupe with a coding agent as the writer, on your own login; no API key. Run from anywhere (on Windows: in Git Bash):
#   bash scripts/build_with_agent.sh codex listmonk [options of `dupe build`, e.g. --run builds/second-try]
#   MODEL=<name> EFFORT=xhigh bash scripts/build_with_agent.sh claude listmonk     # default: the agent's own model, high effort
# Stopped (a usage limit, a closed laptop)? Run it again: it goes on where it was.
#
# The agent gets the task and six tools that open only the writer's folder. Its shell, web search and plugins are switched off,
# so it cannot look at the hidden tests, the exam or the app's source code.
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd -W 2>/dev/null || pwd)   # on Windows the agents need a Windows path
USAGE="usage: bash scripts/build_with_agent.sh <codex|claude> <app> [options of dupe build]"
AGENT=${1:?$USAGE}; APP=${2:?$USAGE}; shift 2
RUN=builds/$APP
ARGS=("$@")
for ((i = 0; i < ${#ARGS[@]}; i++)); do
  [ "${ARGS[i]}" = "--run" ] && RUN=${ARGS[i + 1]}
done
case $AGENT in
  codex) command -v codex >/dev/null || { echo "Codex is not installed: https://developers.openai.com/codex/cli"; exit 1; } ;;
  claude) command -v claude >/dev/null || { echo "Claude Code is not installed: https://code.claude.com/docs"; exit 1; } ;;
  *) echo "$USAGE"; exit 1 ;;
esac

dupe() { docker compose -f docker-compose.dev.yml run --rm -T dupe "$@" </dev/null; }
EMPTY=$(mktemp -d)                  # the agent starts in an empty folder
clean_up() {
  rmdir "$EMPTY" 2>/dev/null
  # another build may still need the judge
  [ -n "$(docker compose -f docker-compose.dev.yml ps -q dupe 2>/dev/null; docker ps -q --filter label=com.docker.compose.project=dupe --filter label=com.docker.compose.service=dupe)" ] \
    || docker compose -f docker-compose.dev.yml stop judge >/dev/null 2>&1
}
trap clean_up EXIT
SERVER="[\"compose\",\"-f\",\"$ROOT/docker-compose.dev.yml\",\"run\",\"--rm\",\"-T\",\"dupe\",\"build-tools\",\"$RUN\"]"

write_codex() {
  local off=() more=(-c "model_reasoning_effort=\"${EFFORT:-high}\"") f
  for f in shell_tool unified_exec apps plugins multi_agent browser_use browser_use_external computer_use image_generation hooks goals view_image; do
    off+=(--disable "$f")
  done
  [ -n "${MODEL:-}" ] && more+=(-m "$MODEL")
  codex exec --ignore-user-config --skip-git-repo-check -s read-only -C "$EMPTY" "${off[@]}" \
    -c 'web_search="disabled"' -c 'tool_output_token_limit=20000' \
    -c 'mcp_servers.dupe.command="docker"' -c "mcp_servers.dupe.args=$SERVER" \
    -c 'mcp_servers.dupe.startup_timeout_sec=180' -c 'mcp_servers.dupe.tool_timeout_sec=1500' \
    -c 'mcp_servers.dupe.default_tools_approval_mode="approve"' -c 'mcp_servers.dupe.required=true' \
    ${CODEX_OPTIONS:-} "${more[@]}" - <"$RUN/prompt.md"
}

write_claude() {
  local more=(--effort "${EFFORT:-high}") prompt=$PWD/$RUN/prompt.md
  [ -n "${MODEL:-}" ] && more+=(--model "$MODEL")
  # --system-prompt: the usual one would tell the agent about this machine and its memories
  (cd "$EMPTY" && MCP_TIMEOUT=180000 MCP_TOOL_TIMEOUT=1500000 claude -p --restricted --setting-sources "" --tools "" \
    --system-prompt "You are a careful software engineer. You work alone, only with the tools you are given." \
    --strict-mcp-config --mcp-config "{\"mcpServers\":{\"dupe\":{\"command\":\"docker\",\"args\":$SERVER}}}" \
    --allowedTools "mcp__dupe" --permission-prompts none --no-session-persistence ${CLAUDE_OPTIONS:-} "${more[@]}" <"$prompt")
}

dupe build "$APP" "${ARGS[@]}"; code=$?
while [ $code -eq 3 ]; do
  "write_$AGENT" || { echo "The agent stopped before it was done. Run this again to go on."; exit 1; }
  dupe build "$APP" "${ARGS[@]}" --written; code=$?
done
exit $code
