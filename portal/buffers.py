"""state.bin access helpers for portal (mmap cache, commands, camera mirror)."""

from __future__ import annotations

import math
import os
from collections import OrderedDict
from typing import Optional

from worker.state import CamState, StateBuffer, StateBufferError

EL_MIN = math.radians(5.0)
EL_MAX = math.radians(85.0)
DIST_MIN = 0.3
DIST_MAX = 50.0


def shm_root() -> str:
    return os.environ.get("FOGSIM_SHM_DIR", "/dev/shm/fogsim")


def state_path_for(sid: str) -> str:
    return os.path.join(shm_root(), sid, "state.bin")


def api_socket_for(sid: str) -> str:
    return os.path.join(shm_root(), sid, "api.sock")


class BufferPool:
    """Bounded cache of open mmaps (one writer-coordinated StateBuffer per sid)."""

    def __init__(self, max_open: int = 64):
        self.max_open = max(1, max_open)
        self._bufs: "OrderedDict[str, StateBuffer]" = OrderedDict()

    def get(self, sid: str, path: Optional[str] = None, writable: bool = True) -> StateBuffer:
        if sid in self._bufs:
            buf = self._bufs.pop(sid)
            self._bufs[sid] = buf
            return buf
        if path is None:
            path = state_path_for(sid)
        buf = StateBuffer.open(path, writable=writable)
        self._bufs[sid] = buf
        while len(self._bufs) > self.max_open:
            _, old = self._bufs.popitem(last=False)
            try:
                old.close()
            except Exception:
                pass
        return buf

    def drop(self, sid: str) -> None:
        buf = self._bufs.pop(sid, None)
        if buf is not None:
            try:
                buf.close()
            except Exception:
                pass

    def close_all(self) -> None:
        for sid in list(self._bufs):
            self.drop(sid)


def apply_reset(buf: StateBuffer) -> int:
    """Portal-only reset: clear input slot, bump epoch, clear user debug slot."""
    epoch = buf.request_reset()
    try:
        buf.fb.invalidate(epoch, 0)
    except Exception:
        pass
    try:
        buf.user.invalidate(epoch, 0)
    except Exception:
        pass
    return epoch


def apply_pause(buf: StateBuffer, paused: bool) -> None:
    buf.set_desired_paused(1 if paused else 0)


def apply_input(buf: StateBuffer, servo_deg: Optional[float] = None,
                left_mps: Optional[float] = None,
                right_mps: Optional[float] = None) -> bool:
    """Latest-wins input update. Non-finite fields are ignored; returns applied."""
    cur = buf.read_input()
    servo = cur.servo_deg if servo_deg is None else float(servo_deg)
    left = cur.left_mps if left_mps is None else float(left_mps)
    right = cur.right_mps if right_mps is None else float(right_mps)
    if servo_deg is not None and not math.isfinite(servo):
        return False
    if left_mps is not None and not math.isfinite(left):
        return False
    if right_mps is not None and not math.isfinite(right):
        return False
    buf.write_input(servo, left, right)
    return True


def apply_view_op(state: CamState, op: str, dx: float = 0.0, dy: float = 0.0,
                  dz: float = 0.0) -> CamState:
    """Update absolute camera desired state for one UI input event (DESIGN §8.4)."""
    for v in (dx, dy, dz):
        if not math.isfinite(float(v)):
            return state
    st = CamState(
        seq=state.seq, target_x=state.target_x, target_y=state.target_y,
        target_z=state.target_z, distance=state.distance,
        azimuth=state.azimuth, elevation=state.elevation)
    if op == "orbit":
        st.azimuth = state.azimuth - float(dx) * 0.005
        st.elevation = max(EL_MIN, min(EL_MAX, state.elevation + float(dy) * 0.005))
    elif op == "pan":
        dist = max(DIST_MIN, min(DIST_MAX, state.distance))
        az, el = state.azimuth, state.elevation
        # Camera right and camera-up vectors in contract (x fwd, y left, z up).
        rx, ry, rz = -math.sin(az), math.cos(az), 0.0
        ux = -math.sin(el) * math.cos(az)
        uy = -math.sin(el) * math.sin(az)
        uz = math.cos(el)
        k = 0.0015 * dist
        st.target_x = state.target_x + rx * (-float(dx) * k) + ux * (float(dy) * k)
        st.target_y = state.target_y + ry * (-float(dx) * k) + uy * (float(dy) * k)
        st.target_z = state.target_z + rz * (-float(dx) * k) + uz * (float(dy) * k)
    elif op == "zoom":
        st.distance = max(DIST_MIN, min(DIST_MAX,
                                       state.distance * math.exp(float(dz) * 0.0012)))
    else:
        raise ValueError(f"unknown view op: {op}")
    return st


def apply_view(buf: StateBuffer, op: str, dx: float = 0.0, dy: float = 0.0,
               dz: float = 0.0) -> CamState:
    state = buf.read_cam()
    new_state = apply_view_op(state, op, dx, dy, dz)
    buf.write_cam(new_state)
    return new_state
