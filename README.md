# UI Capability Runtime

A focused computer-use vertical slice for turning one model-guided UI run into a typed, reviewable capability and replaying that capability deterministically with no model in the execution path.

The concrete target is a synthetic credit-union operations console built to resemble a hostile legacy surface: server-rendered pages, table layouts, an iframe workspace, no test IDs, runtime business/error states, and a final irreversible control that automation must not press.

> **Submission gate:** `evidence/` contains locally validated evidence produced by the clearly labeled `scripted-test-double`. It proves the compiler, replay engine, guardrails, outcome taxonomy, cross-tenant fallback, and same-session handoff, but it is not a substitute for the required genuine LLM discovery run. Before submitting, run `scripts/run_live_end_to_end.sh` with your own model key and commit `evidence/live/`.

## What the vertical slice demonstrates

```mermaid
flowchart LR
    G[GoalRequest\ncontract + target + policy] --> D[DiscoveryRunner]
    O[Pluggable model provider\nGemini free tier / OpenAI] --> D
    D --> S[ComputerSurface\nPlaywright adapter]
    S --> L[Live legacy UI]
    D --> C[Artifact compiler]
    C --> A[Sealed CapabilityArtifact\nYAML + SHA-256 digest]
    A --> R[ReplayRunner\nno model dependency]
    I[Invocation inputs] --> R
    R --> S
    R --> X[RunResult\nsuccess / business outcome / failure]
    R --> H[HandoffCoordinator]
    H --> U[Operator console\nsame page + same cookies]
```

The implementation covers:

- an observe → decide → act discovery loop with multimodal state;
- a versioned capability contract with typed inputs and outputs;
- ranked locator bundles rather than a transcript or a single brittle selector;
- deterministic replay with per-step checkpoints and sealed-artifact verification;
- explicit business, recoverable, human-required, and hard-failure outcomes;
- route/action allowlists, risk classification, and irreversible-action blocking;
- structured JSONL logs, screenshots, intervention records, and Playwright traces;
- a real control lease and operator console over the same browser session;
- one artifact replayed against two branded tenant variants.

## Setup

Requirements: Python 3.11 or newer and a Chromium-compatible environment.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev,gemini]"
python -m playwright install chromium
pytest
```

Create local configuration without committing secrets:

```bash
cp .env.example .env
export GEMINI_API_KEY="..."
export GEMINI_MODEL="gemini-2.5-flash"
```

The default live provider is Gemini because the Gemini Developer API offers a free tier for supported models. Create the key in Google AI Studio; no billing account is required for the Free Tier. This repository sends only synthetic demo data. Google documents that Free Tier content may be used to improve its products, so do **not** use this free configuration with real bank data; production regulated workloads should use an approved paid/enterprise endpoint and evidence controls.

The Gemini dependency is optional for deterministic replay and offline tests. The default live path uses `--provider gemini`; OpenAI remains an optional adapter via `pip install -e ".[openai]"`. Replay imports neither provider.

## Required live demo path

The shortest reviewer path is one command after setup:

```bash
GEMINI_API_KEY="..." scripts/run_free_end_to_end.sh
```

`run_free_end_to_end.sh` pins the live provider to Gemini. `scripts/run_live_end_to_end.sh` is provider-selectable: set `LIVE_PROVIDER=openai` plus `OPENAI_API_KEY` if you want to demonstrate the same architecture with OpenAI instead.

That script starts the synthetic target, performs a genuine LLM-guided discovery, saves `artifacts/open-subaccount-live.yaml`, replays it without a model, copies the artifact into `evidence/live/`, and runs the submission verifier.

The equivalent commands, shown explicitly, are:

```bash
# Terminal 1: target application
capability-runtime demo-app

# Terminal 2: genuine model-guided discovery
capability-runtime discover \
  --request examples/open_subaccount.request.yaml \
  --provider gemini \
  --model "${GEMINI_MODEL:-gemini-2.5-flash}" \
  --artifact artifacts/open-subaccount-live.yaml \
  --evidence-dir evidence/live \
  --handoff manual \
  --headed \
  --input tenant=acme \
  --input member_id=12345 \
  --input account_type=Savings \
  --input 'nickname=Rainy Day' \
  --input opening_deposit=25.00

# No-model production path
capability-runtime replay artifacts/open-subaccount-live.yaml \
  --evidence-dir evidence/live \
  --handoff manual \
  --headed \
  --input tenant=acme \
  --input member_id=12345 \
  --input account_type=Savings \
  --input 'nickname=Rainy Day' \
  --input opening_deposit=25.00

python scripts/verify_submission.py
```

A successful free-tier discovery log has `mode: discovery`, `provider: gemini-generate-content`, and `model_calls > 0`. A replay log has `mode: deterministic_replay` and `llm_decision_calls: 0`. The verifier also accepts the optional `openai-responses` provider.

## Offline reviewer path

This path requires no model key and is intentionally not represented as LLM evidence:

```bash
capability-runtime demo
```

Generated files go to the ignored `evidence/runtime-offline/` directory so the curated checked-in evidence is not overwritten. It exercises discovery compilation through a test double, then runs five deterministic scenarios:

| Scenario | Input | Expected result |
|---|---|---|
| Happy path | `member_id=12345` | review reference output |
| Business outcome | `member_id=00000` | `member_not_found`, not a crash |
| Recoverable host delay | `member_id=55555` | bounded wait/recheck, then success |
| Human handoff | `member_id=24680` | automation → human → automation on one session |
| Tenant variant | `tenant=pine` | same artifact succeeds with alternate labels |

The environment used to produce the checked-in evidence had a managed system Chromium that became unstable after several launches in one parent process; the scenarios were therefore validated in clean processes. The standard Playwright-pinned browser used in local development and CI does not depend on that environment-specific fallback.

## Target application

Open `http://127.0.0.1:8765/tenant/acme` after running `capability-runtime demo-app`.

Synthetic identifiers:

| Member | Surface behavior |
|---|---|
| `12345` | normal happy path |
| `00000` | expected `member_not_found` business outcome |
| `55555` | transient host delay followed by automatic recovery |
| `24680` | manual identity review requiring handoff |
| `77777` | permission-denied hard failure |

The goal is to prepare a sub-account request and stop at the review screen. `Confirm and Create` is deliberately irreversible and blocked by policy.

## Capability artifact

The artifact is an agent-facing contract, not a recording of model prose. Its major sections are:

```yaml
schema_version: "1.0"
capability:          # id, semantic version, approval state, provenance
contract:
  inputs: [...]      # typed, validated, sensitivity-classified
  outputs: [...]     # typed, sensitivity-classified
steps:
  - action: fill
    value_template: "{{member_id}}"
    target:
      semantic_name: Member Number
      candidates:    # role, label, visible text, stable CSS, visual fallback
        - strategy: role
          role: textbox
          value: Member Number
    checkpoint: [...]
success_condition: [...]
outcomes: [...]      # business / recoverable / human_required / hard_failure
safety: [...]        # origins, routes, action types, risk policy, persistence policy
compatibility: [...] # app family, versions, tenant overrides, drift fingerprint
artifact_digest: ... # SHA-256 of canonical content
```

Discovery records parameter tokens such as `{{member_id}}`; invocation values are never baked into the capability. Replay rejects a modified artifact whose digest no longer matches.

## Deterministic targeting and replay

For each observed control, the surface adapter constructs a ranked locator bundle:

1. accessibility role plus accessible name;
2. associated label, placeholder, title, or alternative text;
3. exact visible text;
4. stable attribute CSS, then structural CSS as a last web fallback;
5. a low-confidence coordinate hint reserved for visual/desktop adapters.

Replay accepts a candidate only when it resolves unambiguously, or when one match is uniquely confirmed by a control fingerprint. It does not silently choose the first of several matches. Clicks are not blindly retried because they may be non-idempotent; bounded retries apply only to fill, select, extract, and wait operations. Every transition is followed by an explicit checkpoint.

## Human handoff

Run replay with `--handoff manual`. When a human-required rule matches, the runtime:

1. writes an intervention JSON document and screenshot;
2. transfers a single `ControlLease` from `automation` to `human`;
3. exposes the live page at `http://127.0.0.1:7331`;
4. lets the operator click the screenshot, type, press keys, and signal resume;
5. records human actions and transfers the lease back before automation continues.

The Playwright `BrowserContext` and `Page` stay alive throughout; cookies, frame state, and navigation history are preserved. `--handoff auto` exists only as a deterministic evidence harness for the synthetic manual-review button.

## CLI reference

```bash
capability-runtime discover --help
capability-runtime replay --help
capability-runtime validate artifacts/open-subaccount.yaml
capability-runtime approve artifacts/open-subaccount.yaml
capability-runtime catalog --directory artifacts
capability-runtime demo-app
```

`approve` changes the lifecycle state and reseals the artifact. A production service would authorize that transition through review controls rather than a local CLI.

## Evidence

`evidence/manifest.json` indexes the checked-in offline runs. Each run can include:

- `*.jsonl`: structured, redacted event stream;
- `*-result.yaml`: typed terminal result;
- `*-start.png`, `*-success.png`, or `*-failure.png`;
- `*-trace.zip`: Playwright trace with screenshots and DOM snapshots;
- `*-intervention.json` and `*-intervention.png` for handoff;
- `example-capability.yaml`: sealed artifact generated from discovery.

`evidence/OFFLINE_EVIDENCE_NOTICE.md` makes the provenance of the current discovery evidence explicit. `evidence/live/` is the required destination for the final genuine model run.

## Tests and CI

```bash
pytest
```

The suite covers typed input validation, artifact tamper detection, parameterization, route/action policy, irreversible-action handling, redaction, control ownership, semantic Playwright observation/action, and the architectural invariant that replay imports no model provider. GitHub Actions installs the pinned Playwright Chromium and runs the same suite.

## Repository layout

```text
src/capability_runtime/
  discovery.py          model-guided observe/decide/act orchestration
  compiler.py           transcript-independent capability compiler
  replay.py             deterministic production executor
  models.py             typed schema and result contracts
  policy.py             allowlists and risk enforcement
  handoff.py             intervention and control transfer
  operator_console.py    minimal same-session operator surface
  surface/               surface abstraction + Playwright adapter
  providers/             Gemini/OpenAI adapters + explicit offline test double
src/demo_app/                synthetic legacy credit-union UI
examples/                goal/contract/policy declaration
artifacts/               generated capabilities
evidence/                artifacts, logs, traces, screenshots, results
tests/                   unit and browser-adapter tests
```

## Security notes

The demo uses synthetic data only. Logs replace sensitive invocation literals, artifacts contain templates instead of values, declared sensitive outputs are redacted in persisted result files, and secrets are excluded from the repository. Screenshots and traces can still contain whatever a real surface renders; a production deployment needs encrypted evidence storage, strict retention, tenant isolation, approved model endpoints, and visual redaction before persistence. Those controls are documented as cuts rather than implied by the sample.
