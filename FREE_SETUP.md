# Free live-evidence setup

This repository can satisfy the assignment's required genuine LLM discovery run without enabling paid API billing.

## 1. Get a Gemini Developer API key

Create a key in Google AI Studio for a Free Tier project. Do not commit it.

## 2. Install the free live provider

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev,gemini]'
python -m playwright install chromium
pytest
```

## 3. Export the key for this terminal only

```bash
export GEMINI_API_KEY='YOUR_KEY'
export GEMINI_MODEL='gemini-2.5-flash'
```

Verify without printing the secret:

```bash
test -n "$GEMINI_API_KEY" && echo 'Gemini key configured'
```

## 4. Generate genuine discovery + deterministic replay evidence

```bash
scripts/run_free_end_to_end.sh
```

A good final line is:

```text
PASS: genuine discovery evidence, sealed artifact, and no-model replay found
```

## 5. Recheck before committing

```bash
pytest
python scripts/verify_submission.py
git grep -nE 'AIza[0-9A-Za-z_-]{20,}|sk-proj[-]' || true
```

Then inspect `evidence/live/`, commit the generated evidence and `artifacts/open-subaccount-live.yaml`, and push the public repository.

## Data-use boundary

The Free Tier is used only against the repository's synthetic local banking surface. Do not use real customer, banking, PII, credential, or regulated data with this demo configuration. A production deployment should use an institution-approved endpoint and evidence-retention controls.

## Gemini structured-output compatibility note

The Gemini provider uses `response_json_schema` with a portable explicit schema, then re-validates every model response through the strict Pydantic `ActionDecision` contract. This avoids legacy `response_schema` conversion issues while preserving runtime validation.
