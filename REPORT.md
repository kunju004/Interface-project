# Architecture

The system is a single-process vertical slice with explicit boundaries rather than a set of premature services. `DiscoveryRunner` accepts a `GoalRequest`, invocation values, a decision provider, and a `ComputerSurface`. On every iteration it captures a screenshot, accessibility snapshot, visible text, frame structure, and a bounded inventory of controls. A pluggable `DecisionProvider` (Gemini by default, OpenAI optional) returns one structured `ActionDecision`; the runner policy-checks and executes that decision, records only normalized actions, and stops on success, timeout, max steps, a known outcome, or escalation.

The successful normalized actions go to `compiler.py`, which emits a sealed `CapabilityArtifact`. Model prose and ephemeral element references are not part of the artifact. The compiler replaces invocation values with parameter tokens, attaches ranked target candidates and fingerprints, and derives checkpoints from the observed post-action state.

`ReplayRunner` is a separate production path. It validates the artifact digest and invocation contract, specializes reviewed tenant overrides, executes the fixed steps, checks policy before each action, verifies checkpoints, and returns a typed `RunResult`. It imports no decision provider and records `llm_decision_calls: 0`. The shared surface seam contains perception and action mechanics; orchestration, policy, outcomes, and artifact semantics remain surface-independent.

I chose Python, Pydantic, Playwright, and YAML because the interesting work is schema and control flow rather than infrastructure. A local intentionally legacy banking proxy gives deterministic test states without automating a third-party site or using real credentials. The trade-off is that this demonstrates the runtime contract rather than production authentication, tenancy, or deployment topology.

# Artifact schema

The artifact is designed as a callable capability. `capability` carries identity, semantic version, lifecycle state, provenance, and discovery model metadata. `contract` defines validated, typed inputs and outputs with sensitivity labels. `target` identifies the app family and parameterized entry point. `steps` contain normalized actions, value templates, ranked locator bundles, risk class, retry policy, preconditions, and post-action checkpoints. `success_condition` is independent of the final click. `outcomes` encode known business, recoverable, human-required, and hard-failure states. `safety` travels with the artifact so execution cannot accidentally omit its allowlist. `compatibility` records vendor/app family, versions, tenant overrides, and a drift fingerprint.

A `ControlTarget` stores a semantic name, frame path, candidates, and a fingerprint. Candidates preserve why they were selected and their relative confidence: role/name and associated label first, visible semantics next, stable-attribute CSS after that, and structural or coordinate fallbacks last. This is more reviewable and resilient than a single generated selector while remaining deterministic at replay time.

The artifact is serialized as YAML for human review and validated through strict Pydantic models. A SHA-256 digest covers canonical content; replay rejects tampering. Runtime values such as the member ID and opening amount are represented as `{{parameter}}` tokens, not recorded literals. The schema intentionally does not serialize raw screenshots, model messages, or extracted sensitive values.

# Determinism & error handling

Replay has no model-based decision branch. It resolves each target using the artifact’s ordered locator candidates. A locator must be unique; when several elements match, replay requires a unique fingerprint match instead of selecting the first element. Frame traversal is explicit. The same artifact recorded on the Acme tenant also replays on the Pine tenant because stable form names and structure act as lower-ranked fallbacks when branded labels differ.

Retries are bounded and action-aware. Fill, select, extract, and wait operations may be retried because they are idempotent in this contract. Clicks are attempted once; blindly retrying a click could duplicate a mutation. After every step, replay evaluates known outcomes and then verifies the recorded checkpoint. Final success is asserted separately, and all required outputs must be present.

The result taxonomy is deliberate. `business_outcome` reports legitimate domain results such as `member_not_found`. `recoverable` rules consume a local retry budget and re-evaluate the surface; the demo’s transient host delay exercises this path. `human_required` transfers control instead of pretending the run failed. `hard_failure` stops with a structured `FailureDetail`. Unknown locator, policy, checkpoint, timeout, contract, surface, and provider errors retain category, step, expected condition, observed state, locator attempts, screenshot, and trace references.

JSONL logs provide the audit trail. Playwright traces and screenshots provide the richer signal needed to debug waits, frames, and target resolution. The checked-in offline evidence includes a successful replay, a not-found business outcome, transient recovery, handoff, and a second tenant variant.

Two runtime issues surfaced during live Gemini integration and were fixed rather than worked around. First, flash-lite intermittently omitted element_ref on extract decisions because the JSON schema handed to the model only marked kind/reason as required; Pydantic correctly rejected the malformed decision, and I addressed this by strengthening the schema description and system prompt and adding a bounded repair retry that feeds the exact validation error back to the model. Second, the compiler's build_success_condition fell back to a page_contains check against the discovery-selected terminal text, but that text lived inside a readonly <input>'s value attribute — which inner_text() structurally cannot see — producing an artifact whose success condition could never pass on replay. The fix makes the compiler detect value-bearing controls and emit a value_equals condition against the element instead.

# Heterogeneity & multi-tenant

`ComputerSurface` is the boundary between capability semantics and device mechanics. The current adapter maps `ControlTarget` candidates to Playwright frames and locators. A desktop adapter would implement the same observe, resolve, act, extract, condition, screenshot, and human-input operations using an accessibility API plus visual coordinates. Role/name, visible text, fingerprints, and coordinate candidates already have surface-neutral representations; CSS is simply one web-specific candidate type that a desktop adapter would ignore.

For hostile legacy web applications, the observer walks iframes, favors the accessibility tree, and keeps screenshot/coordinate context rather than assuming a clean DOM. For a truly canvas-only or remote-desktop surface, a visual adapter could populate the same `ObservedControl` model from OCR, icon matching, or a computer-use provider and record a visual anchor candidate.

Multi-tenant reuse is represented by `app_family`, `recorded_variant`, supported versions, drift fingerprints, and per-variant step-target overrides. The runtime first applies reviewed overrides, then uses the common locator bundle. In production, replay telemetry would aggregate success by app family/version, quarantine artifacts below a stability threshold, and route repeated unmatched fingerprints to re-discovery or review. I implemented a small cross-tenant proof: one artifact recorded on `acme` completes against `pine`, whose labels and branding differ.

# Escalation & handoff

Known human-only conditions, unsafe model decisions, and risky steps converge on `HandoffCoordinator`. It writes an intervention request containing capability, goal, step, reason, URL, and screenshot. A `ControlLease` has exactly one owner: `automation`, `human`, or `none`. Every automated or operator action checks that owner, and every transfer is logged.

For manual handoff, the original Playwright context and page remain alive while a small FastAPI operator console starts on port 7331. It streams current screenshots and forwards coordinate clicks, typing, and key presses onto the same page and event loop. The operator signals resume; only then does the lease transfer back to automation. Cookies, iframe state, and navigation history are therefore preserved. The evidence harness uses `--handoff auto` to click the synthetic manual-review control through the same lease seam, but the `--handoff manual` mechanism is real and interactive.

When policy requires approval for an irreversible artifact step, automation does not re-issue that action after resume. The human must perform it while holding control, after which replay only verifies the checkpoint. That conservative rule avoids turning approval into an automatic second click.

# Safety

The artifact carries explicit allowed origins, route regexes, action types, maximum unattended risk, blocked control-name patterns, and sensitivity classes that may never be persisted. Policy checks the top page and frame URLs and runs before every action. Controls such as `Confirm and Create` are blocked. Generic irreversible actions require human control; safe reads and reversible form preparation can run unattended.

Discovery records parameter references rather than values. Event logging replaces sensitive invocation literals, credentials, token-shaped strings, and sensitive output values. Persisted result files redact outputs whose declared sensitivity is in `never_persist`; raw values can still be returned in process to the authorized caller. The sample data is synthetic, and `.env`, credentials, and API keys are excluded from source control.

The limit is visual evidence: a screenshot or browser trace can contain anything rendered by the target. A production system needs encrypted tenant-scoped evidence storage, short retention, access auditing, screenshot/DOM redaction, an approved model endpoint, network egress controls, and a secret manager. The demo does not claim those deployment controls.

# Cuts

I deliberately did not build queues, workers, a database, distributed locks, real bank authentication, or a full capability registry. The CLI catalog and approval state show the seams without obscuring the core. I also did not implement a desktop adapter, OCR-based target discovery, visual drift scoring, bounded LLM recovery during replay, or a production approval workflow. The coordinate candidate and `ComputerSurface` protocol define where those additions belong.

The local operator console is intentionally minimal: screenshot polling rather than video streaming, coordinate/text/key actions rather than full co-browsing, and no operator identity provider. It is enough to prove pause, same-session control, action capture, and resume.

The checked-in discovery evidence is generated by an explicitly labeled scripted test double because this build environment had no model API credential. It must not be submitted as the required model evidence. scripts/run_free_end_to_end.sh performs the genuine Gemini discovery using the Gemini Developer API Free Tier, then deterministic replay, evidence copy, and automated verification. That evidence/live/ output is committed in this repository. OpenAI remains an interchangeable live adapter to demonstrate that discovery-provider choice is outside the artifact and replay contract. The free Gemini tier is intentionally limited to this synthetic surface because Google documents different data-use terms for free and paid tiers; real regulated data would require an approved paid/enterprise endpoint. With more time, the next priorities would be visual evidence redaction, artifact stability scoring and approval gates, and one desktop accessibility adapter.
