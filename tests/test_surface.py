import asyncio
from urllib.parse import quote

from capability_runtime.models import ActionDecision, DecisionKind
from capability_runtime.surface.playwright_surface import PlaywrightSurface


def test_playwright_surface_observes_and_acts_through_semantic_controls() -> None:
    async def scenario() -> None:
        html = """
        <!doctype html><html><body>
        <h1 id="heading">Member Lookup</h1>
        <label>Member ID <input name="member_id"></label>
        <button onclick="document.getElementById('heading').textContent='Member Detail'">Search</button>
        </body></html>
        """
        surface = PlaywrightSurface(headless=True)
        await surface.start("data:text/html," + quote(html))
        try:
            first = await surface.observe(1)
            field = next(item for item in first.controls if item.role == "textbox")
            button = next(item for item in first.controls if item.role == "button")
            assert any(
                candidate.strategy.value in {"role", "label"}
                for candidate in field.target.candidates
            )
            await surface.execute_decision(
                ActionDecision(
                    kind=DecisionKind.FILL,
                    reason="test",
                    element_ref=field.ref,
                    input_name="member_id",
                ),
                first,
                {"member_id": "12345"},
            )
            second = await surface.observe(2)
            assert next(
                item for item in second.controls if item.role == "textbox"
            ).value == "12345"
            button = next(item for item in second.controls if item.role == "button")
            await surface.execute_decision(
                ActionDecision(
                    kind=DecisionKind.CLICK,
                    reason="test",
                    element_ref=button.ref,
                ),
                second,
                {"member_id": "12345"},
            )
            final = await surface.observe(3)
            assert "Member Detail" in final.visible_text
        finally:
            await surface.close()

    asyncio.run(scenario())
