from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from portal.sessions import (
    InvalidSessionState, SessionError, SessionLimitExceeded, SessionNotFound,
    utc_now,
)
from portal.validation import ValidationError
from tests.util import (
    FakeProc, SpawnRecorder, insert_session, make_state_buffer,
)
from worker.state import FrameMeta, StateBuffer


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def test_create_session_reentry_limit_and_spawn_failure(manager):
    rec = SpawnRecorder(pid=111111)
    manager._spawn = rec
    row, existing = manager.create_session("tok1", "demo", "demo_car")
    assert existing is False and row["status"] == "starting"
    assert row["pgid"] == 111111 and row["worker_pid"] == 111111
    sid = row["id"]
    sid_dir = manager.session_dir(sid)
    for name in ("world.json", "track.png", "vehicle.json", "session.json", "worker.log"):
        assert (sid_dir / name).exists(), name
    info = json.loads((sid_dir / "session.json").read_text())
    assert info["state_path"] == manager.state_path(sid)
    assert len(rec.calls) == 1
    cmd, kwargs = rec.calls[0]
    assert cmd[1:3] == ["-m", "worker.session"] and str(sid_dir) in cmd
    assert kwargs["start_new_session"] is True
    assert kwargs["env"]["FOGSIM_SID"] == sid
    assert kwargs["env"]["FOGSIM_API_PORT"] == str(manager.api_port)

    row2, existing2 = manager.create_session("tok1", "demo", "demo_car")
    assert existing2 is True and row2["id"] == sid and len(rec.calls) == 1
    with pytest.raises(ValidationError):
        manager.create_session("..", "demo", "demo_car")
    with pytest.raises(ValidationError):
        manager.create_session("tok2", "no_such_world", "demo_car")
    with pytest.raises(ValidationError):
        manager.create_session("tok2", "demo", "no_such_vehicle")
    manager.max_sessions = 1
    with pytest.raises(SessionLimitExceeded):
        manager.create_session("tok2", "demo", "demo_car")

    manager.max_sessions = 0
    manager._spawn = SpawnRecorder(fail=OSError("boom"))
    with pytest.raises(SessionError):
        manager.create_session("tok3", "demo", "demo_car")
    failed = [s for s in manager.list_sessions()
              if s["token"] == "tok3" and s["status"] == "failed"]
    assert failed and "spawn failed" in (failed[0]["message"] or "")
    assert not manager.session_dir(failed[0]["id"]).exists()
    assert manager.get_active_by_token("tok3") is None


def test_monitor_starting_running_paused_and_timeouts(manager):
    clock = [1000.0]
    manager._time = lambda: clock[0]
    manager._spawn = SpawnRecorder(pid=222222)
    row, _ = manager.create_session("tok1", "demo", "demo_car")
    sid = row["id"]
    buf = StateBuffer.create(manager.state_path(sid), 16, 12, free_w=8, free_h=6)
    with manager._connect() as conn:
        conn.execute("UPDATE sessions SET created_at=? WHERE id=?", (_iso(clock[0]), sid))
    buf.set_ready(car=True, freecam=True, worker=True)
    buf.processed.write(FrameMeta(epoch=0, seq=0, valid=1), bytes(16 * 12 * 3))
    buf.set_worker_heartbeat(int(clock[0] * 1e9))
    buf.set_sim_counters(1, 1000)
    manager.monitor_once()
    row = manager.get_by_sid(sid)
    assert row["status"] == "running" and row["started_at"]

    buf.set_sim_state(1)
    clock[0] += 6.0
    buf.set_worker_heartbeat(int(clock[0] * 1e9))
    manager.monitor_once()
    assert manager.get_by_sid(sid)["status"] == "paused"

    buf.set_sim_state(0)
    clock[0] += 0.5
    buf.set_worker_heartbeat(int(clock[0] * 1e9))
    buf.set_sim_counters(2, 2000)
    manager.monitor_once()
    assert manager.get_by_sid(sid)["status"] == "running"
    clock[0] += 5.5
    buf.set_worker_heartbeat(int(clock[0] * 1e9))
    manager.monitor_once()
    row = manager.get_by_sid(sid)
    assert row["status"] == "failed" and "stalled" in row["message"]
    assert not Path(manager.state_path(sid)).parent.exists()
    buf.close()

    clock[0] = 2000.0
    manager._spawn = SpawnRecorder(pid=333333)
    row, _ = manager.create_session("tok2", "demo", "demo_car")
    sid2 = row["id"]
    with manager._connect() as conn:
        conn.execute("UPDATE sessions SET created_at=? WHERE id=?",
                     (_iso(clock[0] - 100), sid2))
    clock[0] = 2005.0
    manager.monitor_once()
    row2 = manager.get_by_sid(sid2)
    assert row2["status"] == "failed" and "start timeout" in row2["message"]

    manager._spawn = SpawnRecorder(pid=444444)
    row, _ = manager.create_session("tok3", "demo", "demo_car")
    sid3 = row["id"]
    manager._active_procs[sid3] = FakeProc(pid=444444, rc=1)
    manager.monitor_once()
    row3 = manager.get_by_sid(sid3)
    assert row3["status"] == "failed" and "worker exited" in row3["message"]

    clock[0] = 3000.0
    insert_session(manager, token="tokhb", sid="hb000001", status="running", pid=555555)
    manager._active_procs["hb000001"] = FakeProc(pid=555555)
    b = StateBuffer.create(manager.state_path("hb000001"), 16, 12, free_w=8, free_h=6)
    b.set_worker_heartbeat(int((clock[0] - 10) * 1e9))
    manager.monitor_once()
    rowh = manager.get_by_sid("hb000001")
    assert rowh["status"] == "failed" and "heartbeat" in rowh["message"]
    b.close()


def test_commands_and_stop(manager):
    insert_session(manager, token="tok", sid="cmd00001", status="running", pid=None)
    b = StateBuffer.create(manager.state_path("cmd00001"), 16, 12, free_w=8, free_h=6)
    manager.pause_token("tok", True)
    assert b.desired_paused() == 1
    manager.pause_token("tok", False)
    assert b.desired_paused() == 0
    b.write_input(3.0, 0.5, 0.5)
    epoch = b.reset_epoch()
    manager.reset_token("tok")
    assert b.reset_epoch() == epoch + 1 and b.read_input().servo_deg == 0.0
    manager.set_input("tok", servo=1.25, left=0.5, right=-0.5)
    assert b.read_input().servo_deg == pytest.approx(1.25)
    old = b.read_cam()
    manager.view_token("tok", "orbit", dx=50.0, dy=0.0)
    assert b.read_cam().azimuth == pytest.approx(old.azimuth - 0.25)
    insert_session(manager, token="st", sid="cmd00002", status="starting", pid=None)
    with pytest.raises(InvalidSessionState):
        manager.pause_token("st", True)
    with pytest.raises(SessionNotFound):
        manager.pause_token("missing", True)

    insert_session(manager, token="stoptok", sid="stop0001", status="running", pid=666666)
    manager._active_procs["stop0001"] = FakeProc(pid=666666)
    b2 = StateBuffer.create(manager.state_path("stop0001"), 16, 12, free_w=8, free_h=6)
    result = asyncio.run(manager.stop_sid("stop0001", wait_worker=0.05, term_wait=0.05))
    assert result["status"] == "stopped" and result["stopped_at"]
    assert manager.get_active_by_token("stoptok") is None
    assert not Path(manager.state_path("stop0001")).parent.exists()
    assert "stop0001" not in manager._active_procs
    assert asyncio.run(manager.stop_sid("stop0001"))["status"] == "stopped"
    assert asyncio.run(manager.stop_by_token("stoptok")) is None
    b.close()
    b2.close()


def test_seed_samples(tmp_path, shm_root):
    from portal.sessions import SessionManager
    root = Path(__file__).resolve().parents[1]
    m = SessionManager(data_dir=str(tmp_path / "fresh"), app_root=str(root))
    m.init_db()
    m.seed_samples()
    assert (m.worlds_dir / "demo" / "world.json").is_file()
    assert (m.worlds_dir / "demo" / "track.png").is_file()
    assert (m.worlds_dir / "national2025" / "world.json").is_file()
    assert (m.vehicles_dir / "demo_car.json").is_file()
    # Existing sample must not be overwritten or duplicated.
    sentinel = m.worlds_dir / "demo" / "world.json"
    sentinel.write_text("custom")
    m.seed_samples()
    assert sentinel.read_text() == "custom"
    m.pool.close_all()


def test_reconcile_retention_and_shutdown(manager):
    insert_session(manager, token="orphan", sid="rec00001", status="running", pid=999998)
    buf = StateBuffer.create(manager.state_path("rec00001"), 16, 12, free_w=8, free_h=6)
    sdir = manager.session_dir("rec00001")
    sdir.mkdir(parents=True)
    buf.close()
    manager.reconcile()
    row = manager.get_by_sid("rec00001")
    assert row["status"] == "failed" and row["message"] == "portal restarted"
    assert not Path(manager.state_path("rec00001")).parent.exists()
    assert sdir.exists()  # logs retained for retention window

    now = manager._time()
    for i, age_days in enumerate((0, 1, 9)):
        sid = f"old0000{i}"
        tok = f"oldt{i}"
        ts = _iso(now - age_days * 86400)
        insert_session(manager, token=tok, sid=sid, status="stopped",
                       created_at=ts)
        with manager._connect() as conn:
            conn.execute("UPDATE sessions SET created_at=?, stopped_at=? WHERE id=?",
                         (ts, ts, sid))
        d = manager.session_dir(sid)
        d.mkdir(parents=True)
        (d / "worker.log").write_text("x")
    removed = manager.cleanup_retention(keep_count=50, keep_days=7)
    assert removed == 1
    assert manager.get_by_sid("old00002") is None
    assert manager.get_by_sid("old00000") is not None
    assert manager.get_by_sid("old00001") is not None
    assert not manager.session_dir("old00002").exists()
    removed2 = manager.cleanup_retention(keep_count=1, keep_days=7)
    assert removed2 >= 2
    assert manager.get_by_sid("old00000") is not None

    called = []

    async def fake_stop(sid):
        called.append(sid)
        return {"id": sid, "status": "stopped"}

    insert_session(manager, token="sd", sid="shut0001", status="running", pid=None)
    manager.stop_sid = fake_stop
    asyncio.run(manager.shutdown())
    assert called == ["shut0001"]

