#!/usr/bin/env bash
set -euo pipefail
LIVE_PROVIDER="${LIVE_PROVIDER:-gemini}"
case "$LIVE_PROVIDER" in
  gemini)
    : "${GEMINI_API_KEY:?Set GEMINI_API_KEY first}"
    MODEL="${GEMINI_MODEL:-gemini-2.5-flash}"
    ;;
  openai)
    : "${OPENAI_API_KEY:?Set OPENAI_API_KEY first}"
    MODEL="${OPENAI_MODEL:-gpt-5-mini}"
    ;;
  *) echo "LIVE_PROVIDER must be gemini or openai" >&2; exit 2 ;;
esac

capability-runtime discover \
  --request examples/open_subaccount.request.yaml \
  --provider "$LIVE_PROVIDER" \
  --model "$MODEL" \
  --artifact artifacts/open-subaccount-live.yaml \
  --evidence-dir evidence/live \
  --handoff manual \
  --headed \
  --input tenant=acme \
  --input member_id=12345 \
  --input account_type=Savings \
  --input 'nickname=Rainy Day' \
  --input opening_deposit=25.00
