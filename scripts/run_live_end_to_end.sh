#!/usr/bin/env bash
set -euo pipefail

# Free-by-default live evidence: Gemini Developer API free tier.
# OpenAI remains supported by setting LIVE_PROVIDER=openai.
LIVE_PROVIDER="${LIVE_PROVIDER:-gemini}"
case "$LIVE_PROVIDER" in
  gemini)
    : "${GEMINI_API_KEY:?Set GEMINI_API_KEY (free from Google AI Studio) before running live discovery}"
    MODEL="${GEMINI_MODEL:-gemini-2.5-flash}"
    ;;
  openai)
    : "${OPENAI_API_KEY:?Set OPENAI_API_KEY before running OpenAI discovery}"
    MODEL="${OPENAI_MODEL:-gpt-5-mini}"
    ;;
  *)
    echo "LIVE_PROVIDER must be gemini or openai" >&2
    exit 2
    ;;
esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p evidence/live artifacts
find evidence/live -mindepth 1 ! -name .gitkeep -delete

BROWSER_FLAG="--headed"
if [[ "${HEADLESS:-0}" == "1" ]]; then
  BROWSER_FLAG="--headless"
fi

python -m uvicorn demo_app.app:app --host 127.0.0.1 --port 8765 --log-level warning &
SERVER_PID=$!
cleanup() { kill "$SERVER_PID" 2>/dev/null || true; }
trap cleanup EXIT

READY=0
for _ in $(seq 1 100); do
  if python - <<'PY'
import urllib.request
try:
    urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=0.2).read()
except Exception:
    raise SystemExit(1)
PY
  then
    READY=1
    break
  fi
  sleep 0.1
done
if [[ "$READY" != "1" ]]; then
  echo "Demo application did not become healthy on http://127.0.0.1:8765" >&2
  exit 1
fi

echo "Live discovery provider: $LIVE_PROVIDER ($MODEL)"

capability-runtime discover \
  --request examples/open_subaccount.request.yaml \
  --provider "$LIVE_PROVIDER" \
  --model "$MODEL" \
  --artifact artifacts/open-subaccount-live.yaml \
  --evidence-dir evidence/live \
  --handoff manual \
  "$BROWSER_FLAG" \
  --input tenant=acme \
  --input member_id=12345 \
  --input account_type=Savings \
  --input 'nickname=Rainy Day' \
  --input opening_deposit=25.00

capability-runtime replay artifacts/open-subaccount-live.yaml \
  --evidence-dir evidence/live \
  --handoff manual \
  "$BROWSER_FLAG" \
  --input tenant=acme \
  --input member_id=12345 \
  --input account_type=Savings \
  --input 'nickname=Rainy Day' \
  --input opening_deposit=25.00

cp artifacts/open-subaccount-live.yaml evidence/live/example-capability.yaml
python scripts/verify_submission.py
