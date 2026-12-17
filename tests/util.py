"""Shared test helpers (fake worker process, gateway thread, buffers)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from portal.gateway import GatewayServer
from portal.sessions import SessionManager, utc_now
from worker.state import StateBuffer


class FakeProc:
    def __init__(self, pid: int = 424242, rc: Optional[int] = None):
        self.pid = pid
        self.rc = rc
        self.waited = False

    def poll(self):
        return self.rc

    def wait(self, timeout=None):
        self.waited = True
        return self.rc if self.rc is not None else 0


class SpawnRecorder:
    def __init__(self, pid: int = 424242, fail: Optional[Exception] = None):
        self.calls = []
        self.pid = pid
        self.fail = fail

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if self.fail is not None:
            raise self.fail
        return FakeProc(self.pid)


def insert_session(manager: SessionManager, token: str = "tok", sid: str = "aaaa0001",
                   status: str = "running", world: str = "demo",
                   vehicle: str = "demo_car", created_at: Optional[str] = None,
                   pid: Optional[int] = None, pgid: Optional[int] = None) -> Dict[str, Any]:
    now = created_at or utc_now()
    with manager._connect() as conn:
        conn.execute(
            "INSERT INTO sessions(id, token, world, vehicle, status, pgid, worker_pid, created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (sid, token, world, vehicle, status, pgid if pgid is not None else pid,
             pid, now))
    return manager.get_by_sid(sid)


def make_state_buffer(manager: SessionManager, sid: str, raw_w: int = 64,
                      raw_h: int = 48, free_w: int = 32, free_h: int = 24) -> StateBuffer:
    path = manager.state_path(sid)
    buf = StateBuffer.create(path, raw_w, raw_h, free_w=free_w, free_h=free_h)
    return buf


def start_gateway_thread(manager: SessionManager):
    ready = threading.Event()
    holder: Dict[str, Any] = {}

    def run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        gw = GatewayServer(manager, host="127.0.0.1", port=0)
        loop.run_until_complete(gw.start())
        holder.update(loop=loop, gw=gw, port=gw.bound_port)
        ready.set()
        try:
            loop.run_forever()
        finally:
            loop.close()

    th = threading.Thread(target=run, daemon=True)
    th.start()
    if not ready.wait(5.0):
        raise RuntimeError("gateway thread did not start")

    def stop():
        gw = holder["gw"]
        loop = holder["loop"]
        try:
            fut = asyncio.run_coroutine_threadsafe(gw.close(), loop)
            fut.result(timeout=5.0)
        except Exception:
            pass
        loop.call_soon_threadsafe(loop.stop)
        th.join(timeout=5.0)

    return holder["port"], stop


def wait_for(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())
