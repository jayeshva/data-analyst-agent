"""Saved conversations: a list you can reopen, continue and delete.

Storage (under ANALYST_HOME, default ./var):
  conversations.sqlite   one row per conversation (title, dataset, files, provider, timestamps)
  checkpoints.sqlite     LangGraph checkpoints, one thread per conversation (the model's history,
                         query ids + SQL, charts, the rendered turns, costs)
  uploads/<id>/          files uploaded for that conversation (demo datasets are referenced in place)

Open conversations keep a live AnalystAgent (DuckDB database + provider client) in a small
LRU cache; anything evicted or lost on restart is rebuilt from the files and the checkpoint
the next time it is opened.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from .agent import AnalystAgent
from .datastore import DataStore
from .graph import build_graph

ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ConversationGone(LookupError):
    pass


@dataclass
class Live:
    meta: dict
    agent: AnalystAgent
    busy: threading.Lock = field(default_factory=threading.Lock)
    last_used: float = field(default_factory=time.time)


class ConversationManager:
    def __init__(self, home: str | Path | None = None, max_live: int | None = None):
        self.home = Path(home or os.getenv("ANALYST_HOME") or ROOT / "var")
        self.uploads = self.home / "uploads"
        self.uploads.mkdir(parents=True, exist_ok=True)
        self.max_live = max_live or int(os.getenv("ANALYST_MAX_OPEN", "6"))
        self._db = sqlite3.connect(self.home / "conversations.sqlite", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db_lock = threading.Lock()
        with self._db_lock, self._db:
            self._db.execute("""CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, dataset TEXT NOT NULL, source TEXT NOT NULL,
                files TEXT NOT NULL, provider TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                turns INTEGER NOT NULL DEFAULT 0)""")
        self.saver = SqliteSaver(sqlite3.connect(self.home / "checkpoints.sqlite", check_same_thread=False))
        self.saver.setup()
        self.graph = build_graph(self.saver)
        self._live: OrderedDict[str, Live] = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ metadata
    def _row(self, cid: str) -> dict | None:
        with self._db_lock:
            r = self._db.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()
        return _meta(r) if r else None

    def list(self) -> list[dict]:
        with self._db_lock:
            rows = self._db.execute("SELECT * FROM conversations ORDER BY updated_at DESC").fetchall()
        return [_meta(r) for r in rows]

    def _update(self, cid: str, **fields) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._db_lock, self._db:
            self._db.execute(f"UPDATE conversations SET {sets} WHERE id = ?", (*fields.values(), cid))

    # ------------------------------------------------------------------ lifecycle
    def new_id(self) -> str:
        return uuid.uuid4().hex[:16]

    def upload_dir(self, cid: str) -> Path:
        d = self.uploads / cid
        d.mkdir(parents=True, exist_ok=True)
        return d

    def create(self, cid: str, *, dataset: str, source: str, files: list[Path], provider: str) -> Live:
        """Load the files (raises ValueError on unreadable data) and register the conversation."""
        store = DataStore.from_files(files)
        agent = AnalystAgent(store, provider=provider, graph=self.graph, thread_id=cid)
        now = _now()
        meta = {"id": cid, "title": dataset, "dataset": dataset, "source": source,
                "files": [str(f) for f in files], "provider": provider,
                "created_at": now, "updated_at": now, "turns": 0}
        with self._db_lock, self._db:
            self._db.execute(
                "INSERT INTO conversations (id, title, dataset, source, files, provider, created_at, updated_at, turns) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (cid, meta["title"], dataset, source, json.dumps(meta["files"]), provider, now, now))
        return self._remember(Live(meta, agent))

    def open(self, cid: str) -> Live:
        with self._lock:
            live = self._live.get(cid)
            if live:
                self._live.move_to_end(cid)
                live.last_used = time.time()
                return live
        meta = self._row(cid)
        if meta is None:
            raise ConversationGone("Conversation not found. It may have been deleted.")
        files = [Path(f) for f in meta["files"]]
        missing = [f.name for f in files if not f.exists()]
        if missing:
            raise ConversationGone(f"The data for this conversation is missing ({', '.join(missing)}).")
        store = DataStore.from_files(files)
        state = self.graph.get_state({"configurable": {"thread_id": cid}}).values or {}
        provider = state.get("provider") or meta["provider"]
        agent = AnalystAgent(store, provider=provider, graph=self.graph, thread_id=cid)
        return self._remember(Live(meta, agent))

    def _remember(self, live: Live) -> Live:
        with self._lock:
            self._live[live.meta["id"]] = live
            while len(self._live) > self.max_live:
                oldest = next((k for k, v in self._live.items() if not v.busy.locked()), None)
                if oldest is None or oldest == live.meta["id"]:
                    break
                del self._live[oldest]
        return live

    def delete(self, cid: str) -> bool:
        with self._lock:
            live = self._live.get(cid)
            if live and live.busy.locked():
                raise RuntimeError("This conversation is still answering a question.")
            self._live.pop(cid, None)
        meta = self._row(cid)
        self.saver.delete_thread(cid)
        with self._db_lock, self._db:
            self._db.execute("DELETE FROM conversations WHERE id = ?", (cid,))
        shutil.rmtree(self.uploads / cid, ignore_errors=True)
        return meta is not None

    def delete_all(self) -> int:
        n = 0
        for m in self.list():
            try:
                n += self.delete(m["id"])
            except RuntimeError:
                pass
        return n

    def rename(self, cid: str, title: str) -> None:
        self._update(cid, title=title.strip()[:120] or "Untitled", updated_at=_now())

    def after_turn(self, live: Live, question: str, suggested_title: str | None = None) -> None:
        """Keep the list up to date: title (the model's suggestion, else the first question),
        turn count, provider."""
        meta = live.meta
        fields = {"updated_at": _now(), "turns": meta["turns"] + 1, "provider": live.agent.llm.id}
        if meta["turns"] == 0 and meta["title"] == meta["dataset"]:
            fields["title"] = clean_title(suggested_title) or _clip(" ".join(question.split()), 80)
        self._update(meta["id"], **fields)
        meta.update(fields)

    def turns(self, live: Live) -> list[dict]:
        return live.agent.state().get("turns", [])


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean_title(raw: object) -> str:
    """A model-suggested chat name, tidied: one line, no quotes or trailing dot, at most 60 chars."""
    if not isinstance(raw, str):
        return ""
    t = " ".join(raw.split()).strip(" \"'`*#.")
    return _clip(t, 60) if len(t) >= 3 else ""


def _meta(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["files"] = json.loads(d["files"])
    return d
