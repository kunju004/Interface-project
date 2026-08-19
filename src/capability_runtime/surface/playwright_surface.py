from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import (
    Browser,
    BrowserContext,
    Frame,
    Locator,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from ..models import (
    ActionDecision,
    ActionKind,
    ActionStep,
    Condition,
    ConditionKind,
    ControlFingerprint,
    ControlTarget,
    DecisionKind,
    FrameSelector,
    LocatorAttempt,
    LocatorCandidate,
    LocatorStrategy,
    Observation,
    ObservedControl,
)
from ..templating import render_template
from .base import LocatorResolutionError, SurfaceError

_CONTROL_SCRIPT = r"""
() => {
  const selector = [
    'a[href]', 'button', 'input', 'select', 'textarea',
    '[role="button"]', '[role="link"]', '[role="textbox"]',
    '[role="checkbox"]', '[role="radio"]', '[role="combobox"]',
    '[contenteditable="true"]'
  ].join(',');

  function visible(el) {
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== 'hidden' && style.display !== 'none' &&
      rect.width > 0 && rect.height > 0;
  }

  function labelText(el) {
    if (el.labels && el.labels.length) {
      return Array.from(el.labels).map(x => x.innerText || x.textContent || '').join(' ').trim();
    }
    const aria = el.getAttribute('aria-labelledby');
    if (aria) {
      return aria.split(/\s+/).map(id => document.getElementById(id)?.innerText || '').join(' ').trim();
    }
    return '';
  }

  function roleOf(el) {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      if (['button','submit','reset','image'].includes(type)) return 'button';
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      return 'textbox';
    }
    return 'generic';
  }

  function nameOf(el) {
    const label = labelText(el);
    return (
      el.getAttribute('aria-label') || label || el.getAttribute('alt') ||
      el.getAttribute('title') ||
      (['button','a'].includes(el.tagName.toLowerCase()) ? (el.innerText || el.textContent || '') : '') ||
      el.getAttribute('placeholder') ||
      ((el.getAttribute('type') || '').toLowerCase() === 'submit' ? el.value : '') ||
      el.getAttribute('name') || ''
    ).replace(/\s+/g, ' ').trim();
  }

  function cssEscape(value) {
    return window.CSS && CSS.escape ? CSS.escape(value) : value.replace(/[^a-zA-Z0-9_-]/g, '\\$&');
  }

  function cssPath(el) {
    const tag = el.tagName.toLowerCase();
    const name = el.getAttribute('name');
    if (name) return `${tag}[name="${name.replace(/"/g, '\\"')}"]`;
    const id = el.id;
    if (id && !/^(ember|react|vue|ctl\d+|auto)[-_]?\d+/i.test(id)) return `#${cssEscape(id)}`;
    const title = el.getAttribute('title');
    if (title) return `${tag}[title="${title.replace(/"/g, '\\"')}"]`;
    const parts = [];
    let node = el;
    while (node && node.nodeType === Node.ELEMENT_NODE && parts.length < 5) {
      let part = node.tagName.toLowerCase();
      if (node.parentElement) {
        const siblings = Array.from(node.parentElement.children).filter(x => x.tagName === node.tagName);
        if (siblings.length > 1) part += `:nth-of-type(${siblings.indexOf(node) + 1})`;
      }
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(' > ');
  }

  return Array.from(document.querySelectorAll(selector))
    .filter(visible)
    .slice(0, 180)
    .map(el => {
      const rect = el.getBoundingClientRect();
      const tag = el.tagName.toLowerCase();
      const type = el.getAttribute('type');
      const label = labelText(el);
      const options = tag === 'select'
        ? Array.from(el.options).map(option => (option.textContent || '').trim()).filter(Boolean)
        : [];
      const parentText = (el.parentElement?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 180);
      const stable = {};
      for (const attr of ['name','type','title','alt','href','aria-label']) {
        const value = el.getAttribute(attr);
        if (value) stable[attr] = value;
      }
      return {
        name: nameOf(el), label, role: roleOf(el), tag, type,
        value: tag === 'select' ? el.options[el.selectedIndex]?.text || '' : (el.value || ''),
        placeholder: el.getAttribute('placeholder') || '',
        title: el.getAttribute('title') || '', alt: el.getAttribute('alt') || '',
        text: (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim(),
        css: cssPath(el), options, nearbyText: parentText, stable,
        box: {x: rect.x, y: rect.y, width: rect.width, height: rect.height}
      };
    });
}
"""

_ELEMENT_METADATA_SCRIPT = r"""
(el) => ({
  tag: el.tagName.toLowerCase(),
  type: el.getAttribute('type') || '',
  nearbyText: (el.parentElement?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 180)
})
"""


class PlaywrightSurface:
    def __init__(
        self,
        *,
        headless: bool = True,
        viewport: tuple[int, int] = (1440, 1000),
        action_timeout_ms: int = 10_000,
        browser_channel: str | None = None,
        browser_executable: str | None = None,
    ) -> None:
        self.headless = headless
        self.viewport = viewport
        self.action_timeout_ms = action_timeout_ms
        self.browser_channel = browser_channel
        self.browser_executable = browser_executable
        self._playwright: Playwright | None = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self._tracing = False

    @property
    def current_url(self) -> str:
        return self.page.url if self.page else ""

    @property
    def all_urls(self) -> list[str]:
        return [frame.url for frame in self.page.frames if frame.url] if self.page else []

    async def start(self, entrypoint: str) -> None:
        self._playwright = await async_playwright().start()
        launch: dict[str, Any] = {"headless": self.headless}
        if self.browser_channel:
            launch["channel"] = self.browser_channel
        if self.browser_executable:
            launch["executable_path"] = self.browser_executable
            self.browser = await self._playwright.chromium.launch(**launch)
        else:
            try:
                # The Playwright-pinned binary is the reproducible default.
                self.browser = await self._playwright.chromium.launch(**launch)
            except Exception:
                # Constrained CI images sometimes preinstall Chromium but block the
                # Playwright CDN. Use that browser only when the pinned one is absent.
                executable = shutil.which("chromium") or shutil.which("google-chrome")
                if not executable:
                    raise
                launch["executable_path"] = executable
                self.browser = await self._playwright.chromium.launch(**launch)
        self.context = await self.browser.new_context(
            viewport={"width": self.viewport[0], "height": self.viewport[1]}, locale="en-US"
        )
        self.context.set_default_timeout(self.action_timeout_ms)
        self.page = await self.context.new_page()
        await self.page.goto(entrypoint, wait_until="domcontentloaded")
        await self._settle()

    async def close(self) -> None:
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self._playwright:
            await self._playwright.stop()
        self.context = None
        self.browser = None
        self.page = None
        self._playwright = None

    async def start_trace(self) -> None:
        if self.context and not self._tracing:
            await self.context.tracing.start(screenshots=True, snapshots=True, sources=True)
            self._tracing = True

    async def stop_trace(self, path: Path) -> None:
        if self.context and self._tracing:
            path.parent.mkdir(parents=True, exist_ok=True)
            await self.context.tracing.stop(path=str(path))
            self._tracing = False

    async def screenshot(self, path: Path | None = None) -> bytes:
        if not self.page:
            raise SurfaceError("surface is not started")
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        return await self.page.screenshot(
            path=str(path) if path else None, full_page=False, animations="disabled"
        )

    async def observe(self, sequence: int) -> Observation:
        if not self.page:
            raise SurfaceError("surface is not started")
        controls: list[ObservedControl] = []
        text_chunks: list[str] = []
        aria_chunks: list[str] = []
        ref_index = 1

        for frame, frame_path in self._walk_frames():
            try:
                text = await frame.locator("body").inner_text(timeout=2_000)
                if text.strip():
                    text_chunks.append(f"[frame {self._frame_label(frame, frame_path)}]\n{text.strip()}")
            except Exception:
                pass
            try:
                aria = await frame.locator("body").aria_snapshot(timeout=2_000)
                if aria.strip():
                    aria_chunks.append(f"[frame {self._frame_label(frame, frame_path)}]\n{aria.strip()}")
            except Exception:
                pass
            try:
                raw_controls = await frame.evaluate(_CONTROL_SCRIPT)
            except Exception:
                raw_controls = []
            for raw in raw_controls:
                semantic = (raw.get("name") or raw.get("text") or raw.get("role") or "control").strip()
                target = self._build_target(raw, frame_path, semantic)
                controls.append(
                    ObservedControl(
                        ref=f"e{ref_index}", semantic_name=semantic,
                        role=raw.get("role") or "generic", tag=raw.get("tag") or "",
                        input_type=raw.get("type"), value=raw.get("value"),
                        options=raw.get("options") or [], frame_path=frame_path,
                        target=target, bounding_box=raw.get("box"),
                    )
                )
                ref_index += 1

        visible_text = "\n\n".join(text_chunks)
        aria_snapshot = "\n\n".join(aria_chunks)
        screenshot = await self.screenshot()
        fingerprint_payload = {
            "urls": self.all_urls,
            "title": await self.page.title(),
            "text": self._normalize_for_fingerprint(visible_text)[:4000],
            "controls": [{"role": item.role, "name": item.semantic_name} for item in controls],
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_payload, sort_keys=True).encode()
        ).hexdigest()[:20]
        return Observation(
            sequence=sequence, url=self.page.url, title=await self.page.title(),
            visible_text=visible_text[:20_000], aria_snapshot=aria_snapshot[:20_000],
            controls=controls, screenshot_png=screenshot, state_fingerprint=fingerprint,
        )

    async def execute_decision(
        self, decision: ActionDecision, observation: Observation, invocation_inputs: dict[str, Any]
    ) -> Any:
        if decision.kind == DecisionKind.WAIT:
            await asyncio.sleep((decision.wait_ms or 100) / 1000)
            return None
        if decision.kind in {DecisionKind.FINISH, DecisionKind.ESCALATE}:
            return None
        control = next((item for item in observation.controls if item.ref == decision.element_ref), None)
        if not control:
            raise SurfaceError(f"unknown observation element ref: {decision.element_ref}")
        locator, _ = await self.resolve_target(control.target)
        value = str(invocation_inputs[decision.input_name]) if decision.input_name else decision.literal_value

        if decision.kind == DecisionKind.CLICK:
            await locator.click()
            await self._settle()
        elif decision.kind == DecisionKind.FILL:
            await locator.fill(value or "")
        elif decision.kind == DecisionKind.SELECT:
            try:
                await locator.select_option(label=value)
            except Exception:
                await locator.select_option(value=value)
        elif decision.kind == DecisionKind.PRESS:
            await locator.press(value or "Enter")
            await self._settle()
        elif decision.kind == DecisionKind.EXTRACT:
            return await self._extract(locator)
        else:
            raise SurfaceError(f"unsupported decision kind: {decision.kind}")
        return None

    async def execute_step(self, step: ActionStep, invocation_inputs: dict[str, Any]) -> Any:
        if step.action == ActionKind.WAIT:
            await asyncio.sleep(step.timeout_ms / 1000)
            return None
        if step.action == ActionKind.NAVIGATE:
            if not self.page or step.value_template is None:
                raise SurfaceError("navigate step requires page and value_template")
            await self.page.goto(render_template(step.value_template, invocation_inputs), wait_until="domcontentloaded")
            await self._settle()
            return None
        if not step.target:
            raise SurfaceError(f"step {step.id} requires target")
        locator, attempts = await self.resolve_target(step.target)
        try:
            if step.action == ActionKind.CLICK:
                await locator.click(timeout=step.timeout_ms)
                await self._settle()
                return None
            if step.action == ActionKind.FILL:
                await locator.fill(render_template(step.value_template or "", invocation_inputs), timeout=step.timeout_ms)
                return None
            if step.action == ActionKind.SELECT:
                value = render_template(step.value_template or "", invocation_inputs)
                try:
                    await locator.select_option(label=value, timeout=step.timeout_ms)
                except Exception:
                    await locator.select_option(value=value, timeout=step.timeout_ms)
                return None
            if step.action == ActionKind.PRESS:
                await locator.press(render_template(step.value_template or "", invocation_inputs), timeout=step.timeout_ms)
                await self._settle()
                return None
            if step.action == ActionKind.EXTRACT:
                return await self._extract(locator)
        except PlaywrightTimeoutError as exc:
            attempts.append(
                LocatorAttempt(
                    strategy=step.target.candidates[0].strategy,
                    value=step.target.candidates[0].value,
                    error=f"action timeout: {exc}",
                )
            )
            raise LocatorResolutionError(
                f"step {step.id} timed out on {step.target.semantic_name!r}", attempts
            ) from exc
        raise SurfaceError(f"unsupported step action: {step.action}")

    async def resolve_target(self, target: ControlTarget) -> tuple[Locator, list[LocatorAttempt]]:
        frame = self._resolve_frame(target.frame_path)
        attempts: list[LocatorAttempt] = []
        for candidate in sorted(target.candidates, key=lambda item: item.confidence, reverse=True):
            try:
                locator = self._locator_for(frame, candidate)
                count = await locator.count()
                attempts.append(
                    LocatorAttempt(strategy=candidate.strategy, value=candidate.value, matched_count=count)
                )
                if count == 1:
                    return locator, attempts
                if count > 1:
                    narrowed = await self._narrow_by_fingerprint(locator, target.fingerprint)
                    if narrowed is not None:
                        return narrowed, attempts
            except Exception as exc:
                attempts.append(
                    LocatorAttempt(strategy=candidate.strategy, value=candidate.value, error=str(exc))
                )
        raise LocatorResolutionError(f"unable to resolve control {target.semantic_name!r}", attempts)

    async def check_condition(
        self, condition: Condition, invocation_inputs: dict[str, Any]
    ) -> tuple[bool, str]:
        expected = render_template(condition.expected, invocation_inputs) if condition.expected is not None else None
        deadline = asyncio.get_running_loop().time() + condition.timeout_ms / 1000
        observed = ""
        while True:
            try:
                ok, observed = await self._check_once(condition, expected)
                if ok:
                    return True, observed
            except Exception as exc:
                observed = str(exc)
            if asyncio.get_running_loop().time() >= deadline:
                return False, observed
            await asyncio.sleep(0.12)

    async def human_click(self, x: float, y: float) -> None:
        if not self.page:
            raise SurfaceError("surface is not started")
        await self.page.mouse.click(x, y)
        await self._settle()

    async def human_type(self, text: str) -> None:
        if not self.page:
            raise SurfaceError("surface is not started")
        await self.page.keyboard.type(text)

    async def human_press(self, key: str) -> None:
        if not self.page:
            raise SurfaceError("surface is not started")
        await self.page.keyboard.press(key)
        await self._settle()

    async def human_click_text(self, text: str) -> None:
        if not self.page:
            raise SurfaceError("surface is not started")
        for frame in self.page.frames:
            locator = frame.get_by_text(text, exact=True)
            if await locator.count() == 1:
                await locator.click()
                await self._settle()
                return
        raise LocatorResolutionError(f"human control could not find text {text!r}")

    async def _check_once(self, condition: Condition, expected: str | None) -> tuple[bool, str]:
        if condition.kind == ConditionKind.NETWORK_IDLE:
            if not self.page:
                return False, "page missing"
            try:
                await self.page.wait_for_load_state("networkidle", timeout=500)
                return True, "network idle"
            except Exception:
                return False, "network not idle"
        if condition.kind == ConditionKind.URL_MATCHES:
            pattern = re.compile(expected or "")
            match = next((url for url in self.all_urls if pattern.search(url)), None)
            return bool(match), match or json.dumps(self.all_urls)
        if condition.kind == ConditionKind.PAGE_CONTAINS:
            if not self.page:
                return False, "page missing"
            chunks: list[str] = []
            for frame in self.page.frames:
                try:
                    chunks.append(await frame.locator("body").inner_text(timeout=500))
                except Exception:
                    pass
            text = "\n".join(chunks)
            return bool(re.search(expected or "", text, re.IGNORECASE | re.MULTILINE)), text[:1200]
        if not condition.target:
            return False, "condition target missing"
        try:
            locator, _ = await self.resolve_target(condition.target)
        except LocatorResolutionError as exc:
            return (True, "target absent") if condition.kind == ConditionKind.HIDDEN else (False, str(exc))
        if condition.kind == ConditionKind.VISIBLE:
            visible = await locator.is_visible()
            return visible, "visible" if visible else "hidden"
        if condition.kind == ConditionKind.HIDDEN:
            visible = await locator.is_visible()
            return not visible, "visible" if visible else "hidden"
        if condition.kind == ConditionKind.TEXT_MATCHES:
            text = await locator.inner_text()
            return bool(re.search(expected or "", text, re.IGNORECASE)), text
        if condition.kind == ConditionKind.VALUE_EQUALS:
            value = await locator.input_value()
            return value == (expected or ""), value
        if condition.kind == ConditionKind.VALUE_NOT_EMPTY:
            value = await locator.input_value()
            return bool(value.strip()), value
        return False, f"unsupported condition: {condition.kind.value}"

    async def _narrow_by_fingerprint(self, locator: Locator, fingerprint: ControlFingerprint) -> Locator | None:
        matched: list[int] = []
        for index in range(await locator.count()):
            item = locator.nth(index)
            try:
                metadata = await item.evaluate(_ELEMENT_METADATA_SCRIPT)
            except Exception:
                continue
            score = 0
            if fingerprint.tag and metadata.get("tag") == fingerprint.tag:
                score += 2
            if fingerprint.input_type and metadata.get("type") == fingerprint.input_type:
                score += 2
            if fingerprint.nearby_text and fingerprint.nearby_text[:60] in metadata.get("nearbyText", ""):
                score += 1
            if score >= 2:
                matched.append(index)
        return locator.nth(matched[0]) if len(matched) == 1 else None

    def _locator_for(self, frame: Frame, candidate: LocatorCandidate) -> Locator:
        if candidate.strategy == LocatorStrategy.ROLE:
            return frame.get_by_role(candidate.role, name=candidate.value, exact=candidate.exact)
        if candidate.strategy == LocatorStrategy.LABEL:
            return frame.get_by_label(candidate.value, exact=candidate.exact)
        if candidate.strategy == LocatorStrategy.PLACEHOLDER:
            return frame.get_by_placeholder(candidate.value, exact=candidate.exact)
        if candidate.strategy == LocatorStrategy.TEXT:
            return frame.get_by_text(candidate.value, exact=candidate.exact)
        if candidate.strategy == LocatorStrategy.TITLE:
            return frame.get_by_title(candidate.value, exact=candidate.exact)
        if candidate.strategy == LocatorStrategy.ALT:
            return frame.get_by_alt_text(candidate.value, exact=candidate.exact)
        if candidate.strategy == LocatorStrategy.CSS:
            return frame.locator("css=" + candidate.value)
        if candidate.strategy == LocatorStrategy.XPATH:
            return frame.locator("xpath=" + candidate.value)
        raise SurfaceError("coordinate locators are reserved for a visual/desktop adapter")

    def _resolve_frame(self, path: list[FrameSelector]) -> Frame:
        if not self.page:
            raise SurfaceError("surface is not started")
        frame = self.page.main_frame
        for selector in path:
            candidates = frame.child_frames
            if selector.name is not None:
                candidates = [child for child in candidates if child.name == selector.name]
            if selector.url_pattern is not None:
                regex = re.compile(selector.url_pattern)
                candidates = [child for child in candidates if regex.search(child.url)]
            if selector.index is not None:
                if selector.index >= len(candidates):
                    raise SurfaceError(f"frame index out of range: {selector.index}")
                frame = candidates[selector.index]
            elif len(candidates) == 1:
                frame = candidates[0]
            else:
                raise SurfaceError(f"frame selector matched {len(candidates)} frames: {selector.model_dump()}")
        return frame

    def _walk_frames(self) -> list[tuple[Frame, list[FrameSelector]]]:
        if not self.page:
            return []
        result: list[tuple[Frame, list[FrameSelector]]] = []

        def visit(frame: Frame, path: list[FrameSelector]) -> None:
            result.append((frame, path))
            for index, child in enumerate(frame.child_frames):
                if child.name:
                    selector = FrameSelector(name=child.name)
                elif child.url and child.url != "about:blank":
                    selector = FrameSelector(url_pattern=self._stable_url_pattern(child.url))
                else:
                    selector = FrameSelector(index=index)
                visit(child, [*path, selector])

        visit(self.page.main_frame, [])
        return result

    def _build_target(self, raw: dict[str, Any], frame_path: list[FrameSelector], semantic: str) -> ControlTarget:
        candidates: list[LocatorCandidate] = []
        role = raw.get("role")
        if role and semantic and role != "generic":
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.ROLE, role=role, value=semantic,
                    confidence=0.98, rationale="accessibility role and user-facing name",
                )
            )
        label = (raw.get("label") or "").strip()
        if label:
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.LABEL, value=label, confidence=0.96,
                    rationale="associated visible form label",
                )
            )
        placeholder = (raw.get("placeholder") or "").strip()
        if placeholder:
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.PLACEHOLDER, value=placeholder, confidence=0.86,
                    rationale="visible placeholder fallback",
                )
            )
        text = (raw.get("text") or "").strip()
        if text and len(text) <= 120:
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.TEXT, value=text, confidence=0.78,
                    rationale="visible text fallback",
                )
            )
        title = (raw.get("title") or "").strip()
        if title:
            candidates.append(
                LocatorCandidate(strategy=LocatorStrategy.TITLE, value=title, confidence=0.76)
            )
        alt = (raw.get("alt") or "").strip()
        if alt:
            candidates.append(
                LocatorCandidate(strategy=LocatorStrategy.ALT, value=alt, confidence=0.76)
            )
        css = (raw.get("css") or "").strip()
        if css:
            stable = "[name=" in css or css.startswith("#") or "[title=" in css
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.CSS, value=css,
                    confidence=0.68 if stable else 0.30,
                    rationale="stable attribute CSS fallback" if stable else "structural CSS last resort",
                )
            )
        box = raw.get("box") or {}
        if box:
            x = float(box.get("x", 0)) + float(box.get("width", 0)) / 2
            y = float(box.get("y", 0)) + float(box.get("height", 0)) / 2
            candidates.append(
                LocatorCandidate(
                    strategy=LocatorStrategy.COORDINATES, value=f"{x:.1f},{y:.1f}",
                    confidence=0.10, rationale="visual/desktop adapter fallback",
                )
            )
        if not candidates:
            candidates.append(
                LocatorCandidate(strategy=LocatorStrategy.CSS, value=raw.get("css") or "body", confidence=0.10)
            )
        return ControlTarget(
            semantic_name=semantic, frame_path=frame_path, candidates=candidates,
            fingerprint=ControlFingerprint(
                tag=raw.get("tag"), input_type=raw.get("type"),
                nearby_text=(raw.get("nearbyText") or "")[:180] or None,
                stable_attributes=raw.get("stable") or {},
            ),
        )

    async def _extract(self, locator: Locator) -> str:
        tag = await locator.evaluate("el => el.tagName.toLowerCase()")
        if tag in {"input", "textarea", "select"}:
            return (await locator.input_value()).strip()
        return (await locator.inner_text()).strip()

    async def _settle(self) -> None:
        if not self.page:
            return
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=2_000)
        except Exception:
            pass
        await self.page.wait_for_timeout(120)

    @staticmethod
    def _normalize_for_fingerprint(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"\b\d{2,}\b", "#", text)).strip()

    @staticmethod
    def _stable_url_pattern(url: str) -> str:
        parts = urlsplit(url)
        return re.escape(parts.path) + r"(?:\?.*)?$"

    @staticmethod
    def _frame_label(frame: Frame, path: list[FrameSelector]) -> str:
        return "main" if not path else (frame.name or frame.url or "child")
