"""Worker process for one FogSim session: state.bin + worldgen + Xvfb + Webots.

Usage: python -m worker.session <sid_dir>
Never listens on ports / never pushes streams. Logs go to stdout/stderr
(portal redirects to worker.log) plus <sid_dir>/webots.log for Webots.
"""

from __future__ import annotations

import json
import math
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from . import frames, worldgen
from .postproc import PostProcessor
from .state import (
    CamState, StateBuffer, DEFAULT_FREE_H, DEFAULT_FREE_W, SIM_RUNNING,
)

LOG_PREFIX = "[worker]"


def log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"{ts} {LOG_PREFIX} {msg}", file=sys.stderr, flush=True)


def default_shm_root() -> str:
    return os.environ.get("FOGSIM_SHM_DIR", "/dev/shm/fogsim")


def state_path_for(sid: str) -> str:
    return os.path.join(default_shm_root(), sid, "state.bin")


def initial_cam_state(world: dict) -> CamState:
    track = world.get("track", {})
    W = float(track.get("width_m", 6.0))
    H = float(track.get("height_m", 4.0))
    hfov = math.radians(60.0)
    vfov = 2 * math.atan(math.tan(hfov / 2) * DEFAULT_FREE_H / DEFAULT_FREE_W)
    dist = max((W / 2) / math.tan(hfov / 2), (H / 2) / math.tan(vfov / 2)) * 1.15
    return CamState(seq=0, target_x=W / 2.0, target_y=H / 2.0, target_z=0.0,
                    distance=dist, azimuth=math.radians(45.0),
                    elevation=math.radians(35.0))


def _start_xvfb(log_file, stop_check) -> tuple[subprocess.Popen, str]:
    r_fd, w_fd = os.pipe()
    proc = subprocess.Popen(
        ["Xvfb", "-displayfd", str(w_fd), "-screen", "0", "1280x800x24",
         "+extension", "GLX", "+render", "-nolisten", "tcp"],
        pass_fds=(w_fd,), stdout=log_file, stderr=subprocess.STDOUT,
    )
    os.close(w_fd)
    display = None
    try:
        deadline = time.monotonic() + 6.0
        buf = b""
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Xvfb exited early rc={proc.returncode}")
            if stop_check():
                raise RuntimeError("stop requested while starting Xvfb")
            r, _, _ = select.select([r_fd], [], [], 0.2)
            if r:
                chunk = os.read(r_fd, 64)
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf:
                    display = buf.split(b"\n", 1)[0].decode().strip()
                    break
        if not display:
            raise RuntimeError("Xvfb did not report display via -displayfd")
    finally:
        os.close(r_fd)
    return proc, display


def _find_webots() -> str:
    home = os.environ.get("WEBOTS_HOME", "/usr/local/webots")
    cand = os.path.join(home, "webots")
    if os.path.exists(cand):
        return cand
    for p in os.environ.get("PATH", "").split(os.pathsep):
        c = os.path.join(p, "webots")
        if os.path.exists(c):
            return c
    return "webots"


class WorkerSession:
    def __init__(self, sid_dir: str):
        self.sid_dir = Path(sid_dir).resolve()
        self.sid = os.environ.get("FOGSIM_SID") or self.sid_dir.name
        self.state_path = state_path_for(self.sid)
        self.mode = os.environ.get("WEBOTS_MODE", "realtime")
        if self.mode not in ("realtime", "fast"):
            self.mode = "realtime"
        self.stop_requested = threading.Event()
        self.world: dict = {}
        self.vehicle: dict = {}
        self.buf: Optional[StateBuffer] = None
        self.postproc: Optional[PostProcessor] = None
        self.xvfb: Optional[subprocess.Popen] = None
        self.webots: Optional[subprocess.Popen] = None
        self.webots_log = None

    def request_stop(self, *_args) -> None:
        self.stop_requested.set()

    def should_stop(self) -> bool:
        if self.stop_requested.is_set():
            return True
        if self.buf is not None and self.buf.stop_flag():
            self.stop_requested.set()
            return True
        return False

    def fail(self, msg: str, rc: int = 1) -> int:
        log(f"FAILED: {msg}")
        self.cleanup_children()
        return rc

    def cleanup_children(self) -> None:
        if self.postproc is not None:
            self.postproc.stop()
        if self.webots is not None and self.webots.poll() is None:
            try:
                self.webots.terminate()
                self.webots.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.webots.kill()
                try:
                    self.webots.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        if self.xvfb is not None and self.xvfb.poll() is None:
            try:
                self.xvfb.terminate()
                self.xvfb.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.xvfb.kill()
        if self.webots_log is not None:
            try:
                self.webots_log.close()
            except Exception:
                pass
            self.webots_log = None

    def write_session_json(self) -> None:
        path = self.sid_dir / "session.json"
        data = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data.update({
            "sid": self.sid,
            "api_port": int(data.get("api_port", os.environ.get("FOGSIM_API_PORT", "31000"))),
            "world": data.get("world", self.world.get("id", "")),
            "vehicle": data.get("vehicle", self.vehicle.get("id", "")),
            "state_path": self.state_path,
        })
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def run(self) -> int:
        try:
            self.world = json.loads((self.sid_dir / "world.json").read_text(encoding="utf-8"))
            self.vehicle = json.loads((self.sid_dir / "vehicle.json").read_text(encoding="utf-8"))
        except Exception as exc:
            log(f"cannot read session snapshot: {exc}")
            return 1

        cam = self.vehicle.get("sensors", {}).get("camera", {})
        raw_w = int(cam.get("width", 640))
        raw_h = int(cam.get("height", 480))
        try:
            self.buf = StateBuffer.create(
                self.state_path, raw_w, raw_h, raw_w, raw_h,
                DEFAULT_FREE_W, DEFAULT_FREE_H)
            self.buf.write_cam(initial_cam_state(self.world))
            self.write_session_json()
        except Exception as exc:
            log(f"state buffer init failed: {exc}")
            return 1

        if self.should_stop():
            log("stop requested before worldgen")
            self.cleanup_children()
            return 0

        try:
            paths = worldgen.generate_worldgen(
                str(self.sid_dir), self.state_path, self.world, self.vehicle,
                track_image_path=str(self.sid_dir / "track.png"))
            scene_path = paths["scene_path"]
            log(f"worldgen ok: {paths['wbt_path']} state={self.state_path}")
        except Exception as exc:
            log(f"worldgen failed: {exc}")
            self.cleanup_children()
            return 1

        if self.should_stop():
            log("stop requested after worldgen")
            self.cleanup_children()
            return 0

        self.postproc = PostProcessor(self.state_path, self.world, self.vehicle)
        self.postproc.start()

        webots_bin = _find_webots()
        webots_home = os.environ.get("WEBOTS_HOME", "/usr/local/webots")
        display = None
        try:
            self.webots_log = open(self.sid_dir / "webots.log", "ab", buffering=0)
            if self.should_stop():
                log("stop requested before Xvfb")
                self.cleanup_children()
                return 0
            self.xvfb, display = _start_xvfb(self.webots_log, self.should_stop)
            log(f"Xvfb display :{display}")

            if self.should_stop():
                log("stop requested before Webots")
                self.cleanup_children()
                return 0

            env = os.environ.copy()
            env["DISPLAY"] = f":{display}"
            env["WEBOTS_HOME"] = webots_home
            env["WEBOTS_MODE"] = self.mode
            env["FOGSIM_SID"] = self.sid
            env["FOGSIM_SCENE"] = scene_path
            env.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
            wbt_rel = os.path.join("worlds", "world.wbt")
            cmd = [webots_bin, "--batch", f"--mode={self.mode}",
                   "--stdout", "--stderr", wbt_rel]
            self.webots = subprocess.Popen(
                cmd, cwd=str(self.sid_dir), env=env,
                stdout=self.webots_log, stderr=subprocess.STDOUT)
            self.buf.set_ready(worker=True)
            self.buf.set_worker_heartbeat(time.time_ns())
            log(f"webots started pid={self.webots.pid} mode={self.mode}")
        except Exception as exc:
            log(f"failed to start simulation: {exc}")
            self.cleanup_children()
            return 1

        log("running")
        exit_code = 0
        last_heartbeat = 0.0
        while True:
            now = time.time()
            if now - last_heartbeat >= 0.1:
                self.buf.set_worker_heartbeat(time.time_ns())
                last_heartbeat = now
            if self.should_stop():
                log("stop requested; terminating children")
                break
            if self.postproc.error:
                log(f"postproc error: {self.postproc.error}")
                self.postproc.error = None
            rc = self.webots.poll()
            if rc is not None:
                if self.should_stop():
                    log("webots exited during stop")
                    break
                log(f"webots exited unexpectedly rc={rc}")
                self.cleanup_children()
                return 1
            if self.xvfb is not None and self.xvfb.poll() is not None:
                log("Xvfb exited unexpectedly")
                self.cleanup_children()
                return 1
            time.sleep(0.05)

        self.buf.set_ready(worker=False)
        self.cleanup_children()
        log("stopped")
        return exit_code


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    sid_dir = argv[1] if len(argv) > 1 else os.environ.get("FOGSIM_SESSION_DIR", "")
    if not sid_dir:
        print("usage: python -m worker.session <sid_dir>", file=sys.stderr)
        return 2
    session = WorkerSession(sid_dir)
    signal.signal(signal.SIGTERM, session.request_stop)
    signal.signal(signal.SIGINT, session.request_stop)
    return session.run()


if __name__ == "__main__":
    raise SystemExit(main())

