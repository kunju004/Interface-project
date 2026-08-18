# Evidence index

This directory contains a curated offline validation set plus a reserved `live/` directory for the required genuine model run.

| Scenario | Run | Expected result | What it proves |
|---|---|---|---|
| Offline discovery | `discover-20260815T210339Z-82136a79` | Success, 8 recorded steps | Observation, action recording, parameterization, artifact compilation, trace capture. This run used the scripted test double. |
| Deterministic happy replay | `replay-20260815T210351Z-a562c9a6` | Success | Saved artifact executes with zero model calls and returns the declared output. |
| Expected business outcome | `replay-20260815T210402Z-9d4a0cb6` | `member_not_found` | A legitimate not-found result is returned as a business outcome, not a crash. |
| Recoverable condition | `replay-20260815T210421Z-7f140da3` | Success after one retry | A known transient host delay is detected, bounded, and recovered. |
| Same-session handoff | `replay-20260815T210437Z-939c8b98` | Success | Intervention routing, screenshot context, automation-to-human control transfer, recorded human action, resume, and completion on the same browser context. |
| Cross-tenant variant | `replay-20260815T210453Z-40b1b789` | Success | Semantic locators and stable-name fallbacks reuse the base artifact on the `pine` tenant variant. |

Each completed run has a structured JSONL event log, YAML result contract, start screenshot, and Playwright trace. Successful runs also include a terminal screenshot. The handoff run includes an intervention request and intervention screenshot.

`manifest.json` lists the selected artifacts and their SHA-256 digests. `OFFLINE_EVIDENCE_NOTICE.md` explains what must be replaced or supplemented before submission. Raw invocation values marked PII or financial are redacted from structured logs and YAML results.
