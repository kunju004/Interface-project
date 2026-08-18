from __future__ import annotations

import base64
import json
from typing import Any

from ..models import ActionDecision, GoalRequest, Observation, RecordedStep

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
""".strip()


class OpenAIDecisionProvider:
    name = "openai-responses"

    def __init__(self, model: str = "gpt-5-mini", api_key: str | None = None) -> None:
        self.model = model
        self.api_key = api_key
        self._client = None

    def _client_instance(self):
        if self._client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:
                raise RuntimeError("install the optional dependency: pip install -e '.[openai]'") from exc
            self._client = AsyncOpenAI(api_key=self.api_key)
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
        image = base64.b64encode(observation.screenshot_png).decode("ascii")
        client = self._client_instance()
        response = await client.responses.parse(
            model=self.model,
            input=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": json.dumps(context, ensure_ascii=False)},
                        {
                            "type": "input_image",
                            "image_url": f"data:image/png;base64,{image}",
                            "detail": "low",
                        },
                    ],
                },
            ],
            text_format=ActionDecision,
        )
        if response.output_parsed is None:
            raise RuntimeError("model returned no structured action decision")
        return response.output_parsed
