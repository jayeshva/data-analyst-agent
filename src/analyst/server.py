"""HTTP API for the web UI.

    uvicorn analyst.server:app --reload --port 8000

Endpoints
  GET    /api/auth                               {"required": bool, "ok": bool} (password protection, see auth.py)
  POST   /api/login  /api/logout                 {"password": "..."} -> session cookie / clear it
  GET    /api/providers                          LLM providers (Claude, Gemini, Sarvam) and whether a key is set
  GET    /api/demos                              demo datasets and example questions
  GET    /api/formats                            file types that can be uploaded
  GET    /api/datasets                           saved datasets (uploads kept for reuse)
  POST   /api/datasets                           {"conversation_id": "...", "name": "..."} save that chat's upload
  PATCH  /api/datasets/{id}  DELETE /api/datasets/{id}   rename / delete a saved dataset
  GET    /api/conversations                      saved conversations, newest first
  POST   /api/conversations                      {"demo": ...}, {"dataset": "<saved id>"} or {"copy_from": "<id>"}, + "provider"
  POST   /api/conversations/upload               multipart files (+ optional "provider") -> new conversation
  GET    /api/conversations/{id}                 profile, settings and every saved turn
  PATCH  /api/conversations/{id}                 {"title": "..."} rename
  DELETE /api/conversations/{id}                 delete the conversation, its checkpoints and uploaded files
  DELETE /api/conversations                      delete all conversations
  POST   /api/conversations/{id}/ask             {"question": "..."} -> Server-Sent Events, one per agent step
  POST   /api/conversations/{id}/stop            stop the question that is running
  POST   /api/conversations/{id}/provider        {"provider": "sarvam"} -> continue on another model
  GET    /api/conversations/{id}/tables/{table}  first rows of a table
  GET    /api/conversations/{id}/html/{rid}      HTML report written by the agent (?download=1)
  GET    /api/conversations/{id}/report.html     whole conversation exported with a fixed template (?turn=, ?download=1)

Conversations are LangGraph threads persisted in SQLite (see conversations.py), so they
survive restarts. If web/dist exists (after `npm run build`), the built frontend is served from "/".
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth
from .config import SETTINGS
from .conversations import ConversationGone, ConversationManager, Live
from .datastore import profile_summary
from .html_report import CSP, build_agent_report, render_report
from .llm import DEFAULT_PROVIDER, PROVIDERS, has_credentials, provider_info
from .loaders import SUPPORTED, file_kind
from .payloads import frame_payload

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
WEB_DIST = ROOT / "web" / "dist"

DEMOS = {
    "parts_sales": {
        "title": "Parts sales",
        "subtitle": "Equipment manufacturer · aftermarket parts orders",
        "questions": ["Why did revenue drop in Q3?", "Was it a supply problem or a demand problem?",
                      "Give me an HTML report on regional performance"],
    },
    "saas_subscriptions": {
        "title": "SaaS subscriptions",
        "subtitle": "B2B software · monthly account snapshots",
        "questions": ["Why did churn go up in spring 2025?", "Where is our MRR growth coming from?",
                      "Analyse this dataset and give me a chart-based overview"],
    },
    "ecommerce_orders": {
        "title": "E-commerce orders",
        "subtitle": "Online home & apparel retailer · order lines",
        "questions": ["Why did Apparel net revenue fall in 2025?", "Which channels are growing fastest?",
                      "Create a downloadable HTML report on returns"],
    },
}

_manager: ConversationManager | None = None


def manager() -> ConversationManager:
    global _manager
    if _manager is None:
        _manager = ConversationManager()
    return _manager


def _check_provider(provider: str | None) -> str:
    pid = provider or DEFAULT_PROVIDER
    if pid not in PROVIDERS:
        raise HTTPException(400, f"Unknown provider '{pid}'. Choose one of: {', '.join(PROVIDERS)}.")
    return pid


def _open(cid: str) -> Live:
    try:
        return manager().open(cid)
    except ConversationGone as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _create(cid: str, dataset: str, source: str, files: list[Path], provider: str | None) -> Live:
    pid = _check_provider(provider)
    try:
        return manager().create(cid, dataset=dataset, source=source, files=files, provider=pid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001 - unreadable data surfaces as a 400, not a 500
        raise HTTPException(400, f"Could not read the data: {e}") from e


def _settings(live: Live) -> dict:
    return {**live.agent.llm.describe(), "max_tool_calls": SETTINGS.max_tool_calls}


def _payload(live: Live, with_turns: bool = True) -> dict:
    agent, meta = live.agent, live.meta
    prof = agent.profile
    state = agent.state()
    demo = DEMOS.get(meta["source"].removeprefix("demo:"), {})
    out = {
        "id": meta["id"],
        "title": meta["title"],
        "name": meta["dataset"],
        "summary": profile_summary(prof),
        "tables": [
            {"table": t, "rows": p["rows"], "columns": p["columns"], "source": p.get("source"),
             "notes": p.get("notes", []), "preview": frame_payload(agent.store.table_df_head(t, 8))}
            for t, p in prof.items()
        ],
        "settings": _settings(live),
        "costs": {k: round(v, 4) for k, v in (state.get("costs") or {}).items()},
        "questions": demo.get("questions", []),
        "can_save": meta["source"] == "upload" or meta["source"].startswith("dataset:"),
        "saved_dataset": manager().saved_from(meta["id"], meta["source"]),
    }
    if with_turns:
        out["turns"] = state.get("turns", [])
    return out


def _summary(meta: dict) -> dict:
    return {k: meta[k] for k in ("id", "title", "dataset", "provider", "created_at", "updated_at", "turns")}


# ----------------------------------------------------------------------
# App
# ----------------------------------------------------------------------
app = FastAPI(title="AI Data Analyst", version="0.3.0")


@app.middleware("http")
async def require_login(request: Request, call_next):
    """With ANALYST_PASSWORD set, every API route but health/login needs the session cookie.
    The web app's own files stay public so the login screen can load."""
    path = request.url.path
    if (auth.enabled() and path.startswith("/api/") and path not in auth.OPEN_PATHS
            and not auth.valid(request.cookies.get(auth.COOKIE))):
        return JSONResponse({"detail": "Please sign in."}, status_code=401)
    return await call_next(request)


class Login(BaseModel):
    password: str = Field(max_length=500)


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@app.get("/api/auth")
def auth_status(request: Request) -> dict:
    return {"required": auth.enabled(), "ok": auth.valid(request.cookies.get(auth.COOKIE))}


@app.post("/api/login")
def login(req: Login, request: Request, response: Response) -> dict:
    if not auth.enabled():
        return {"ok": True}
    who = _client(request)
    wait = auth.THROTTLE.locked_for(who)
    if wait:
        raise HTTPException(429, f"Too many wrong passwords. Try again in {max(1, wait // 60)} min.")
    if not auth.check_password(req.password):
        auth.THROTTLE.fail(who)
        time.sleep(0.6)  # slows down guessing
        raise HTTPException(401, "Wrong password.")
    auth.THROTTLE.clear(who)
    response.set_cookie(auth.COOKIE, auth.make_token(), max_age=auth.max_age(), httponly=True,
                        samesite="lax", secure=request.url.scheme == "https", path="/")
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


class NewConversation(BaseModel):
    demo: str | None = None
    dataset: str | None = None  # a saved dataset id
    copy_from: str | None = None
    provider: str | None = None


class ProviderRequest(BaseModel):
    provider: str


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "default_provider": DEFAULT_PROVIDER}


@app.get("/api/providers")
def providers() -> dict:
    infos = [provider_info(p) for p in PROVIDERS]
    # start new chats on the configured default, or on the first model that has a key
    usable = [i["id"] for i in infos if i["available"]]
    default = DEFAULT_PROVIDER if DEFAULT_PROVIDER in usable or not usable else usable[0]
    return {"default": default, "providers": infos}


@app.get("/api/formats")
def formats() -> dict:
    return {"extensions": SUPPORTED, "max_upload_mb": SETTINGS.max_upload_mb}


@app.get("/api/demos")
def demos() -> list[dict]:
    out = []
    for key, meta in DEMOS.items():
        path = DATA_DIR / f"{key}.csv"
        if path.exists():
            out.append({"id": key, **meta, "size_mb": round(path.stat().st_size / 1e6, 1)})
    return out


@app.get("/api/conversations")
def list_conversations() -> list[dict]:
    return [_summary(m) for m in manager().list()]


@app.post("/api/conversations")
def create_conversation(req: NewConversation) -> dict:
    m = manager()
    if req.demo:
        if req.demo not in DEMOS or not (DATA_DIR / f"{req.demo}.csv").exists():
            raise HTTPException(404, f"Unknown demo dataset '{req.demo}'.")
        live = _create(m.new_id(), DEMOS[req.demo]["title"], f"demo:{req.demo}", [DATA_DIR / f"{req.demo}.csv"],
                       req.provider)
    elif req.dataset:
        ds = m.dataset(req.dataset)
        if ds is None:
            raise HTTPException(404, "That saved dataset no longer exists.")
        cid = m.new_id()
        dest = m.upload_dir(cid)  # the chat gets its own copy, so deleting the dataset keeps the chat
        files = [Path(_copy(Path(f), dest)) for f in ds["files"] if Path(f).exists()]
        if not files:
            raise HTTPException(410, "The files of that saved dataset are missing.")
        live = _create(cid, ds["name"], f"dataset:{ds['id']}", files, req.provider)
    elif req.copy_from:
        src = _open(req.copy_from).meta
        cid = m.new_id()
        files = [Path(f) for f in src["files"]]
        if not src["source"].startswith("demo:"):  # give the new chat its own copy, so deleting one keeps the other
            dest = m.upload_dir(cid)
            files = [Path(_copy(f, dest)) for f in files]
        live = _create(cid, src["dataset"], src["source"], files, req.provider or src["provider"])
    else:
        raise HTTPException(400, "Give a demo name or a conversation to copy the data from.")
    return _payload(live)


def _copy(src: Path, dest_dir: Path) -> str:
    return shutil.copy2(src, dest_dir / src.name)


class SaveDataset(BaseModel):
    conversation_id: str
    name: str | None = Field(None, max_length=120)


class RenameDataset(BaseModel):
    name: str = Field(min_length=1, max_length=120)


def _dataset_out(d: dict) -> dict:
    return {"id": d["id"], "name": d["name"], "tables": d["tables"], "rows": d["rows"],
            "files": [Path(f).name for f in d["files"]], "size_mb": round(d["size_bytes"] / 1e6, 2),
            "created_at": d["created_at"]}


@app.get("/api/datasets")
def list_datasets() -> list[dict]:
    return [_dataset_out(d) for d in manager().list_datasets()]


@app.post("/api/datasets")
def save_dataset(req: SaveDataset) -> dict:
    live = _open(req.conversation_id)
    try:
        return _dataset_out(manager().save_dataset(live, req.name))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.patch("/api/datasets/{did}")
def rename_dataset(did: str, req: RenameDataset) -> dict:
    if manager().dataset(did) is None:
        raise HTTPException(404, "Unknown dataset.")
    manager().rename_dataset(did, req.name)
    return _dataset_out(manager().dataset(did))


@app.delete("/api/datasets/{did}")
def delete_dataset(did: str) -> dict:
    if not manager().delete_dataset(did):
        raise HTTPException(404, "Unknown dataset.")
    return {"ok": True}


@app.post("/api/conversations/upload")
async def upload_conversation(files: list[UploadFile] = File(...), provider: str | None = Form(None),
                              save: bool = Form(False)) -> dict:
    _check_provider(provider)
    if not files:
        raise HTTPException(400, "No files uploaded.")
    m = manager()
    cid = m.new_id()
    dest_dir = m.upload_dir(cid)
    paths: list[Path] = []
    try:
        for f in files:
            name = re.sub(r"[^\w.\- ]", "_", Path(f.filename or "data.csv").name).strip() or "data.csv"
            if file_kind(Path(name)) is None:
                raise HTTPException(400, f"{name}: unsupported file type. Supported: {', '.join(SUPPORTED)}.")
            dest = dest_dir / name
            size = 0
            with dest.open("wb") as out:
                while chunk := await f.read(1 << 20):
                    size += len(chunk)
                    if size > SETTINGS.max_upload_mb * 1_000_000:
                        raise HTTPException(400, f"{name} is larger than {SETTINGS.max_upload_mb} MB.")
                    out.write(chunk)
            paths.append(dest)
        dataset = paths[0].stem if len(paths) == 1 else f"{paths[0].stem} + {len(paths) - 1} more"
        live = _create(cid, dataset, "upload", paths, provider)
        if save:  # "keep this dataset" was ticked when uploading
            manager().save_dataset(live)
        return _payload(live)
    except HTTPException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str) -> dict:
    return _payload(_open(cid))


@app.patch("/api/conversations/{cid}")
def rename_conversation(cid: str, req: RenameRequest) -> dict:
    live = _open(cid)
    manager().rename(cid, req.title)
    live.meta["title"] = req.title.strip()
    return {"ok": True}


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str) -> dict:
    try:
        found = manager().delete(cid)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    if not found:
        raise HTTPException(404, "Conversation not found.")
    return {"ok": True}


@app.delete("/api/conversations")
def delete_all_conversations() -> dict:
    return {"deleted": manager().delete_all()}


@app.post("/api/conversations/{cid}/ask")
def ask(cid: str, req: AskRequest) -> StreamingResponse:
    live = _open(cid)
    if not live.busy.acquire(blocking=False):
        raise HTTPException(409, "Still working on the previous question.")
    question = req.question.strip()

    def stream() -> Iterator[str]:
        finished = False
        suggested = None
        try:
            for ev in live.agent.stream(question):
                if ev["kind"] == "done":
                    finished = True
                elif ev["kind"] == "report" and isinstance(ev.get("report"), dict):
                    suggested = ev["report"].get("chat_title")
                yield f"data: {json.dumps(ev, default=str)}\n\n"
            if finished:
                manager().after_turn(live, question, suggested)
                yield f"data: {json.dumps({'kind': 'saved', 'title': live.meta['title']})}\n\n"
        except Exception as e:  # noqa: BLE001 - report to the UI instead of dropping the stream
            yield f"data: {json.dumps({'kind': 'error', 'message': f'Internal error: {e}'})}\n\n"
            if not finished:
                yield f"data: {json.dumps({'kind': 'done', 'stop': 'api_error', 'tool_calls': 0, 'llm_calls': 0, 'elapsed_s': 0, 'cost': 0, 'currency': live.agent.llm.pricing.currency, 'usage': {}, 'final_text': ''})}\n\n"
        finally:
            live.busy.release()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/conversations/{cid}/stop")
def stop_question(cid: str) -> dict:
    live = _open(cid)
    running = live.busy.locked()
    if running:
        live.agent.stop()
    return {"stopping": running}


@app.post("/api/conversations/{cid}/provider")
def switch_provider(cid: str, req: ProviderRequest) -> dict:
    live = _open(cid)
    pid = _check_provider(req.provider)
    if pid != live.agent.llm.id and not has_credentials(pid):
        info = provider_info(pid)
        raise HTTPException(400, f"{info['label']} is not available on this server: {info['key_hint']}.")
    if live.busy.locked():
        raise HTTPException(409, "Still working on the previous question.")
    if pid != live.agent.llm.id:
        live.agent.switch_provider(pid)
        manager()._update(cid, provider=pid)
        live.meta["provider"] = pid
    return {"settings": _settings(live), "turns": live.agent.state().get("turns", [])}


@app.get("/api/conversations/{cid}/tables/{table}")
def table_rows(cid: str, table: str, limit: int = 50) -> dict:
    live = _open(cid)
    if table not in live.agent.store.tables:
        raise HTTPException(404, "Unknown table.")
    return frame_payload(live.agent.store.table_df_head(table, min(limit, 500)))


@app.get("/api/conversations/{cid}/html/{rid}", response_class=HTMLResponse)
def agent_html_report(cid: str, rid: str, download: bool = False) -> HTMLResponse:
    """An HTML report the agent wrote itself (create_html_report), with charts and tables filled in
    from the data. Sanitised, and served with a CSP that blocks scripts and external loads."""
    live = _open(cid)
    rep = (live.agent.state().get("html_reports") or {}).get(rid) or live.agent.toolbox.html_reports.get(rid)
    if rep is None:
        raise HTTPException(404, "Report not found.")
    doc = build_agent_report(rep["html"], rep["title"], rep.get("assets", {}))
    headers = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
               "Referrer-Policy": "no-referrer"}
    if download:
        stem = re.sub(r"[^\w\-]+", "-", rep["title"]).strip("-")[:60] or "report"
        headers["Content-Disposition"] = f'attachment; filename="{stem}.html"'
    return HTMLResponse(doc, headers=headers)


@app.get("/api/conversations/{cid}/report.html", response_class=HTMLResponse)
def report_html(cid: str, turn: str | None = None, download: bool = False) -> HTMLResponse:
    live = _open(cid)
    turns = live.agent.state().get("turns", [])
    if turn:
        turns = [t for t in turns if t.get("id") == turn]
        if not turns:
            raise HTTPException(404, "Turn not found.")
    tables = [{"table": t, "rows": p["rows"], "columns": p["columns"], "source": p.get("source")}
              for t, p in live.agent.profile.items()]
    doc = render_report(title=live.meta["title"], dataset=live.meta["dataset"], tables=tables, turns=turns)
    headers = {}
    if download:
        stem = re.sub(r"[^\w\-]+", "-", live.meta["title"]).strip("-")[:60] or "report"
        headers["Content-Disposition"] = f'attachment; filename="{stem}.html"'
    return HTMLResponse(doc, headers=headers)


# Serve the built frontend (single-process deployment).
if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        f = WEB_DIST / path
        if path and f.is_file() and WEB_DIST in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(WEB_DIST / "index.html")
