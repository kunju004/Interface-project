from __future__ import annotations

import asyncio
import threading
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict

from .control import ControlLease
from .events import EventLogger
from .models import ControlOwner, InterventionRequest
from .surface.playwright_surface import PlaywrightSurface


class OperatorAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    actor: str = "operator"
    x: float | None = None
    y: float | None = None
    text: str | None = None
    key: str | None = None


class ResumeRequest(BaseModel):
    actor: str = "operator"


_OPERATOR_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Live Session Handoff</title><style>
body{font-family:system-ui,sans-serif;margin:20px;background:#f4f5f7;color:#171717}
main{max-width:1200px;margin:auto}.card{background:white;border:1px solid #bbb;padding:14px;margin-bottom:14px}
img{max-width:100%;border:2px solid #333;cursor:crosshair;background:#ddd}
input,button{font-size:15px;padding:8px;margin:4px}.status{font-weight:700}
</style></head><body><main><h1>Human-in-the-loop session control</h1>
<div class="card"><div id="status" class="status">Loading...</div><div id="reason"></div></div>
<div class="card"><img id="screen" alt="Live browser screenshot"></div>
<div class="card"><label>Operator ID <input id="actor" value="reviewer"></label><br>
<label>Type into focused control <input id="text" placeholder="text"></label>
<button onclick="sendType()">Type</button><button onclick="press('Enter')">Press Enter</button>
<button onclick="press('Tab')">Press Tab</button><button onclick="resume()">Resume automation</button></div>
<p>Click the screenshot to send a coordinate click to the same Playwright page. All actions are recorded.</p>
</main><script>
const screen=document.getElementById('screen');
async function refresh(){const state=await(await fetch('/api/state')).json();
document.getElementById('status').textContent=`Owner: ${state.owner} | ${state.current_url}`;
document.getElementById('reason').textContent=state.intervention?state.intervention.reason:'';
screen.src='/api/screenshot?ts='+Date.now();}
screen.addEventListener('click',async e=>{const r=screen.getBoundingClientRect();
await action({action:'click',x:(e.clientX-r.left)*screen.naturalWidth/r.width,y:(e.clientY-r.top)*screen.naturalHeight/r.height});setTimeout(refresh,250);});
async function action(payload){payload.actor=document.getElementById('actor').value||'operator';
const response=await fetch('/api/action',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)});
if(!response.ok)alert(await response.text());}
async function sendType(){await action({action:'type',text:document.getElementById('text').value});setTimeout(refresh,250);}
async function press(key){await action({action:'press',key});setTimeout(refresh,250);}
async function resume(){const actor=document.getElementById('actor').value||'operator';
const response=await fetch('/api/resume',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({actor})});
if(!response.ok)alert(await response.text());setTimeout(refresh,250);}
setInterval(refresh,1200);refresh();
</script></body></html>"""


class OperatorConsole:
    def __init__(
        self, *, surface: PlaywrightSurface, lease: ControlLease, logger: EventLogger,
        host: str = "127.0.0.1", port: int = 7331,
    ) -> None:
        self.surface = surface
        self.lease = lease
        self.logger = logger
        self.host = host
        self.port = port
        self.url = f"http://{host}:{port}"
        self._main_loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server: uvicorn.Server | None = None
        self._resume = threading.Event()
        self._intervention: InterventionRequest | None = None
        self.app = FastAPI(title="Operator Console")
        self._mount_routes()

    def _mount_routes(self) -> None:
        @self.app.get("/", response_class=HTMLResponse)
        def home() -> str:
            return _OPERATOR_HTML

        @self.app.get("/api/state")
        def state() -> dict[str, Any]:
            return {
                "owner": self.lease.owner.value,
                "current_url": self.surface.current_url,
                "intervention": self._intervention.model_dump(mode="json") if self._intervention else None,
            }

        @self.app.get("/api/screenshot")
        def screenshot() -> Response:
            try:
                return Response(self._run(self.surface.screenshot()), media_type="image/png")
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc

        @self.app.post("/api/action")
        def action(request: OperatorAction) -> dict[str, str]:
            try:
                self._run(self.lease.assert_owner(ControlOwner.HUMAN))
                if request.action == "click":
                    if request.x is None or request.y is None:
                        raise ValueError("click requires x and y")
                    self._run(self.surface.human_click(request.x, request.y))
                    data = {"x": request.x, "y": request.y}
                elif request.action == "type":
                    self._run(self.surface.human_type(request.text or ""))
                    data = {"text_length": len(request.text or "")}
                elif request.action == "press":
                    self._run(self.surface.human_press(request.key or "Enter"))
                    data = {"key": request.key or "Enter"}
                else:
                    raise ValueError(f"unsupported operator action: {request.action}")
                self.logger.emit("human_action", request.actor, action=request.action, **data)
                return {"status": "ok"}
            except Exception as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        @self.app.post("/api/resume")
        def resume(request: ResumeRequest) -> dict[str, str]:
            if self.lease.owner != ControlOwner.HUMAN:
                raise HTTPException(status_code=409, detail="human does not own control")
            self.logger.emit("human_requested_resume", request.actor)
            self._resume.set()
            return {"status": "resume_signaled"}

    async def start(self) -> None:
        if self._thread:
            return
        self._main_loop = asyncio.get_running_loop()
        self._server = uvicorn.Server(
            uvicorn.Config(self.app, host=self.host, port=self.port, log_level="warning", access_log=False)
        )
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        await asyncio.sleep(0.25)

    async def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
        if self._thread:
            await asyncio.to_thread(self._thread.join, 2.0)
        self._thread = None
        self._server = None

    def set_intervention(self, request: InterventionRequest) -> None:
        self._intervention = request
        self._resume.clear()

    async def wait_for_resume(self, timeout_seconds: int) -> bool:
        return await asyncio.to_thread(self._resume.wait, timeout_seconds)

    def _run(self, coroutine):
        if not self._main_loop:
            raise RuntimeError("operator console is not started")
        future = asyncio.run_coroutine_threadsafe(coroutine, self._main_loop)
        return future.result(timeout=20)
