from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from ..models import ActionDecision, GoalRequest, Observation, RecordedStep



def _action_decision_json_schema() -> dict[str, Any]:
    """Portable JSON Schema for Gemini structured output.

    Do not feed ``ActionDecision`` directly through ``response_schema``. Pydantic's
    strict-model config emits ``additionalProperties: false`` and the SDK's legacy
    OpenAPI-schema conversion is not accepted by every Gemini Developer API path.
    We use the native JSON-Schema field instead, then validate the returned object
    with ``ActionDecision`` so the runtime contract remains strict.
    """
    return {
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": [
                    "click", "fill", "select", "press", "wait",
                    "extract", "finish", "escalate",
                ],
            },
            "reason": {"type": "string"},
            "element_ref": {
                "type": "string",
                "description": (
                    "REQUIRED and must be non-empty whenever kind is one of "
                    "click, fill, select, press, or extract. Must exactly match a "
                    "'ref' value from the controls list. Omit only for wait, finish, "
                    "or escalate."
                ),
            },
            "input_name": {"type": "string"},
            "literal_value": {"type": "string"},
            "output_name": {"type": "string"},
            "success_ref": {"type": "string"},
            "success_text": {"type": "string"},
            "escalation_reason": {"type": "string"},
            "wait_ms": {"type": "integer", "minimum": 100, "maximum": 30000},
        },
        "required": ["kind", "reason"],
    }

_SYSTEM_PROMPT = """
You are the decision component in a computer-use discovery loop. You receive a goal, typed
invocation contract, screenshot, accessibility-oriented observation, and inventory of observable
controls. Return exactly one next action using the ActionDecision schema.

Rules:
1. Select only an element_ref present in the current control inventory.
2. For fill/select/press, use input_name when the value comes from the invocation contract. Never
   copy contract values into literal_value.
3. Extract only declared outputs.
4. Never click an apparently irreversible control such as Confirm and Create, Delete, Post, or Send.
   Escalate instead.
5. Finish only when the visible checkpoint is reached and required outputs are extracted.
6. Escalate on permissions, human verification, ambiguity, or unsafe conditions.
7. Keep reason to one concise, audit-friendly sentence; do not provide hidden chain-of-thought.
8. Prefer semantic/accessibility evidence over coordinates when both are available.
9. element_ref is MANDATORY and must be non-empty for click, fill, select, press, and
   extract actions. In particular, extract always targets one specific control in the
   current inventory - never omit element_ref for an extract action. Only wait, finish,
   and escalate may omit element_ref.
""".strip()


class GeminiDecisionProvider:
    """Gemini Developer API provider using multimodal observation + typed structured output."""

    name = "gemini-generate-content"

    def __init__(self, model: str = "gemini-2.5-flash", api_key: str | None = None) -> None:
        self.model = model
        self.api_key = api_key
        self._client = None
        self._types = None

    def _client_instance(self):
        if self._client is None:
            try:
                from google import genai
                from google.genai import types
            except ImportError as exc:
                raise RuntimeError(
                    "install the optional dependency: pip install -e '.[gemini]'"
                ) from exc
            self._client = genai.Client(api_key=self.api_key) if self.api_key else genai.Client()
            self._types = types
        return self._client

    async def decide(
        self,
        request: GoalRequest,
        invocation_inputs: dict[str, Any],
        observation: Observation,
        history: list[RecordedStep],
        outputs: dict[str, Any],
    ) -> ActionDecision:
        controls = [
            {
                "ref": item.ref,
                "role": item.role,
                "name": item.semantic_name,
                "current_value_state": "empty" if not (item.value or "") else "populated",
                "options": item.options,
                "frame": [selector.model_dump(exclude_none=True) for selector in item.frame_path],
            }
            for item in observation.controls
        ]
        context = {
            "goal": request.goal,
            "declared_inputs": {
                spec.name: {
                    "type": spec.type.value,
                    "value": str(invocation_inputs.get(spec.name, "")),
                    "description": spec.description,
                }
                for spec in request.contract.inputs
            },
            "declared_outputs": [item.model_dump(mode="json") for item in request.contract.outputs],
            "outputs_already_extracted": list(outputs),
            "current_url": observation.url,
            "page_title": observation.title,
            "visible_text": observation.visible_text,
            "aria_snapshot": observation.aria_snapshot,
            "controls": controls,
            "recent_actions": [
                {
                    "kind": item.decision.kind.value,
                    "element_ref": item.decision.element_ref,
                    "output_name": item.decision.output_name,
                }
                for item in history[-12:]
            ],
        }

        client = self._client_instance()
        types = self._types
        assert types is not None

        context_text = json.dumps(context, ensure_ascii=False)
        contents: list[Any] = [
            types.Part.from_bytes(data=observation.screenshot_png, mime_type="image/png"),
            context_text,
        ]

        last_error: Exception | None = None
        # One retry: if Gemini returns a decision that fails our stricter Pydantic
        # validation (e.g. a required element_ref missing for a weaker model like
        # flash-lite), feed the exact validation error back and ask it to resend a
        # corrected decision, rather than crashing the whole discovery run.
        for attempt in range(2):
            response = await client.aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=_SYSTEM_PROMPT,
                    temperature=0.1,
                    response_mime_type="application/json",
                    response_json_schema=_action_decision_json_schema(),
                ),
            )
            try:
                decision = self._parse_response(response)
            except (ValidationError, RuntimeError, ValueError) as exc:
                last_error = exc
                if attempt == 0:
                    contents = contents + [
                        response.text or "",
                        (
                            "Your previous response was invalid: "
                            f"{exc}. Resend a single corrected JSON object matching "
                            "the schema. Remember: element_ref is mandatory for "
                            "click, fill, select, press, and extract."
                        ),
                    ]
                    continue
                raise RuntimeError(
                    f"model returned an invalid action decision after retry: {exc}"
                ) from exc
            return decision

        # Unreachable, but keeps type checkers happy.
        raise RuntimeError(f"model returned no structured action decision: {last_error}")

    @staticmethod
    def _parse_response(response: Any) -> ActionDecision:
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, ActionDecision):
            return parsed
        if parsed is not None:
            return ActionDecision.model_validate(parsed)
        if not response.text:
            raise RuntimeError("model returned no structured action decision")
        return ActionDecision.model_validate_json(response.text)