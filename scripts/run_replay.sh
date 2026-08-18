#!/usr/bin/env bash
set -euo pipefail
ARTIFACT="${1:-artifacts/open-subaccount-live.yaml}"

capability-runtime replay "$ARTIFACT" \
  --evidence-dir evidence/live \
  --handoff manual \
  --headed \
  --input tenant=acme \
  --input member_id=12345 \
  --input account_type=Savings \
  --input 'nickname=Rainy Day' \
  --input opening_deposit=25.00
