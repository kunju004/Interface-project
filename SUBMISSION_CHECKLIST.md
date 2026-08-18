# Submission checklist

1. Set up and validate locally:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -e '.[dev,gemini]'
   python -m playwright install chromium
   pytest
   ```
2. Create a free Gemini Developer API key in Google AI Studio, then generate the required genuine model evidence:
   ```bash
   export GEMINI_API_KEY='...'
   export GEMINI_MODEL='gemini-2.5-flash'
   scripts/run_free_end_to_end.sh
   ```
3. Confirm the script ends with `PASS: genuine discovery evidence, sealed artifact, and no-model replay found`.
4. Inspect `evidence/live/`, especially the discovery JSONL, generated artifact, replay result, screenshots, and trace. Confirm the artifact identifies `gemini-generate-content`, the discovery result reports `model_calls > 0`, and replay reports zero model calls.
5. Run `pytest` and `python scripts/verify_submission.py` again.
6. Run `git grep -nE 'AIza[0-9A-Za-z_-]{20,}|sk-proj[-]'` and confirm no secret is committed.
7. Replace the placeholder package author in `pyproject.toml` with your name.
8. Commit `artifacts/open-subaccount-live.yaml` and `evidence/live/`.
9. Push to a **public** GitHub repository and verify it in a private/incognito browser window.
10. Email only the public repository URL to `assignments@interface.ai` from the address you applied with; do not attach a ZIP.

> Safety note: this free-tier path is for the synthetic demo only. Do not send real bank/PII/financial data through a developer free tier.
