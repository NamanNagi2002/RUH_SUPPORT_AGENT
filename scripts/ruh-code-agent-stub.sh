#!/usr/bin/env bash
# Test stub for the real ruh-code-agent CLI.
# Honors the arg contract: --ticket <id> --ticket-key <key> --transcript <path>
# Output protocol per TRD: newline-separated key=value pairs on stdout.
#
# Behavior controlled by env STUB_OUTCOME:
#   ok    (default) → exit 0, prints pr_url + session_log_path  (SUCCESS)
#   nofix            → exit 0, prints outcome=not_actionable     (NOT_ACTIONABLE)
#   fail             → exit 1, prints error=...                   (FAILURE)
#   slow             → like ok but sleeps 30s first

set -eu

TICKET=""
TICKET_KEY=""
TRANSCRIPT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket)      TICKET="$2";      shift 2 ;;
    --ticket-key)  TICKET_KEY="$2";  shift 2 ;;
    --transcript)  TRANSCRIPT="$2";  shift 2 ;;
    *)                                shift   ;;
  esac
done

OUTCOME="${STUB_OUTCOME:-ok}"
LABEL="${TICKET_KEY:-${TICKET:-unknown}}"
LOG="/tmp/ruh-code-agent-${LABEL}-$(date +%s).log"
{
  echo "stub invocation $(date -u +%FT%TZ)"
  echo "ticket=$TICKET"
  echo "ticket_key=$TICKET_KEY"
  echo "transcript=$TRANSCRIPT"
  echo "STUB_OUTCOME=$OUTCOME"
} > "$LOG"

case "$OUTCOME" in
  ok)
    PR=$(( ( RANDOM % 900 ) + 100 ))
    echo "session_log_path=$LOG"
    echo "pr_url=https://github.com/test-ruh/ruh-voice/pull/$PR"
    exit 0
    ;;
  slow)
    sleep 30
    PR=$(( ( RANDOM % 900 ) + 100 ))
    echo "session_log_path=$LOG"
    echo "pr_url=https://github.com/test-ruh/ruh-voice/pull/$PR"
    exit 0
    ;;
  nofix)
    echo "session_log_path=$LOG"
    echo "outcome=not_actionable"
    exit 0
    ;;
  fail)
    echo "session_log_path=$LOG"
    echo "error=simulated failure for testing"
    exit 1
    ;;
  *)
    echo "session_log_path=$LOG"
    echo "error=unknown STUB_OUTCOME=$OUTCOME" >&2
    exit 2
    ;;
esac
