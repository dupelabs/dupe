#!/usr/bin/env bash
# DupeBench: one model writes a dupe of every app from the same recordings and takes the same private exams.
#   bash scripts/dupebench.sh codex gpt-6.2-sol              # all apps
#   bash scripts/dupebench.sh claude claude-opus-5-5 vikunja # only this one
#   EFFORT=medium RUN_NAME=second-try bash scripts/dupebench.sh ...
# Stopped (a usage limit, a closed laptop)? Run it again: finished apps are skipped and the others go on where they were.
set -uo pipefail
cd "$(dirname "$0")/.."
USAGE="usage: bash scripts/dupebench.sh <codex|claude> <model> [apps]"
AGENT=${1:?$USAGE}; export MODEL=${2:?$USAGE} EFFORT=${EFFORT:-high}; shift 2
APPS=("$@"); [ ${#APPS[@]} -eq 0 ] && APPS=(listmonk vikunja medusa)
NAME=${RUN_NAME:-$MODEL-$EFFORT}
dupe() { docker compose -f docker-compose.dev.yml run --rm -T dupe "$@" </dev/null; }
for app in "${APPS[@]}"; do
  echo; echo "=== $NAME: $app"
  dupe dupebench-prepare "$NAME" "$app" || exit 1
  bash scripts/build_with_agent.sh "$AGENT" "$app" --run "builds/bench/$NAME/$app"; code=$?
  # 1 with step "failed" is a result: no version was good enough. Anything else is worth another try, not the next app.
  [ $code -eq 0 ] || grep -q '"step": "failed"' "builds/bench/$NAME/$app/private/loop.json" || exit $code
done
echo; dupe dupebench-table
