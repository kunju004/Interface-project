# Offline evidence notice

The checked-in discovery run under `evidence/discover-20260815T210339Z-82136a79-*` was produced by the deliberately labeled `scripted-test-double`. It validates the observe/act/compiler plumbing without a paid model call, but it **does not satisfy** the assignment's genuine-LLM-discovery requirement.

Before submission, run:

```bash
OPENAI_API_KEY="..." scripts/run_live_end_to_end.sh
```

That command writes a model-provenance artifact, discovery log with `model_calls > 0`, and deterministic replay log with `model_calls == 0` to `evidence/live/`, then runs `scripts/verify_submission.py`. Commit the resulting `evidence/live/` files. Do not delete this notice; it makes the provenance boundary explicit.
