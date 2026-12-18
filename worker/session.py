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
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from . import frames, worldgen
from .envconfig import ideal_envconfig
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
    # -displayfd is reported before GLX/extension initialization has always
    # settled; launching Webots immediately can make it block during startup.
    sock = f"/tmp/.X11-unix/X{display}"
    wait_deadline = time.monotonic() + 5.0
    while time.monotonic() < wait_deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Xvfb exited early rc={proc.returncode}")
        if os.path.exists(sock):
            break
        time.sleep(0.02)
    time.sleep(0.5)
    return proc, display


def _stop_process_group(proc: Optional[subprocess.Popen],
                        term_wait: float = 2.0,
                        force_group: bool = False) -> None:
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    if proc.poll() is None:
        try:
            proc.wait(timeout=term_wait)
        except subprocess.TimeoutExpired:
            pass
    if force_group or proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
    if proc.poll() is None:
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass


def _gpu_render_nodes() -> list[str]:
    dri = Path("/dev/dri")
    if not dri.is_dir():
        return []
    out = []
    for node in sorted(dri.glob("renderD*")):
        try:
            if os.access(node, os.R_OK | os.W_OK):
                out.append(str(node))
        except OSError:
            continue
    return out


def select_renderer(env: Optional[dict] = None) -> tuple[str, list[str], str]:
    """Choose hardware VirtualGL/EGL rendering or software llvmpipe fallback."""
    env = os.environ if env is None else env
    mode = str(env.get("FOGSIM_RENDERER", "auto") or "auto").strip().lower()
    vgl = shutil.which("vglrun")
    nodes = _gpu_render_nodes()
    have_hw = bool(vgl and nodes)
    if mode in ("software", "cpu", "llvmpipe", "off", "0"):
        return "software", [], "explicit software"
    if mode in ("hardware", "gpu", "vgl", "egl", "on", "1"):
        if have_hw:
            return "hardware", [vgl, "-d", "egl"], f"explicit hardware ({nodes[0]})"
        why = []
        if not vgl:
            why.append("vglrun missing")
        if not nodes:
            why.append("no writable /dev/dri/renderD*")
        return "software", [], "hardware requested but " + ", ".join(why) + "; fallback"
    if have_hw:
        return "hardware", [vgl, "-d", "egl"], f"auto hardware ({nodes[0]})"
    why = []
    if not vgl:
        why.append("vglrun missing")
    if not nodes:
        why.append("no writable /dev/dri/renderD*")
    return "software", [], "auto fallback (" + ", ".join(why) + ")"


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
        self.envconfig: dict = ideal_envconfig()
        self.renderer = "software"
        self.renderer_prefix: list[str] = []
        self.renderer_note = ""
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
        if self.webots is not None:
            _stop_process_group(self.webots, term_wait=3.0, force_group=True)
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
        data.pop("token", None)
        data.update({
            "sid": self.sid,
            "api_sock": os.path.join(os.path.dirname(self.state_path), "api.sock"),
            "world": data.get("world", self.world.get("id", "")),
            "vehicle": data.get("vehicle", self.vehicle.get("id", "")),
            "state_path": self.state_path,
            "renderer": self.renderer,
            "renderer_note": self.renderer_note,
            "envconfig": data.get("envconfig"),
        })
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def run(self) -> int:
        try:
            self.world = json.loads((self.sid_dir / "world.json").read_text(encoding="utf-8"))
            self.vehicle = json.loads((self.sid_dir / "vehicle.json").read_text(encoding="utf-8"))
        except Exception as exc:
            log(f"cannot read session snapshot: {exc}")
            return 1
        self.envconfig = worldgen.load_session_envconfig(str(self.sid_dir))
        try:
            (self.sid_dir / "events.log").touch(exist_ok=True)
        except OSError:
            pass
        self.renderer, self.renderer_prefix, self.renderer_note = select_renderer()
        log(f"renderer={self.renderer} ({self.renderer_note})")

        cam = self.vehicle.get("sensors", {}).get("camera", {})
        raw_w = int(cam.get("width", 1280))
        raw_h = int(cam.get("height", 720))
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
                track_image_path=str(self.sid_dir / "track.png"),
                envconfig=self.envconfig)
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

        self.postproc = PostProcessor(self.state_path, self.world, self.vehicle,
                                      envconfig=self.envconfig)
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

            env_base = os.environ.copy()
            env_base["DISPLAY"] = f":{display}"
            env_base["WEBOTS_HOME"] = webots_home
            env_base["WEBOTS_MODE"] = self.mode
            env_base["FOGSIM_SID"] = self.sid
            env_base["FOGSIM_SCENE"] = scene_path
            wbt_rel = os.path.join("worlds", "world.wbt")

            def launch_webots(renderer: str, prefix: list[str]):
                env = env_base.copy()
                if renderer == "hardware":
                    env.pop("LIBGL_ALWAYS_SOFTWARE", None)
                else:
                    env["LIBGL_ALWAYS_SOFTWARE"] = "1"
                cmd = [webots_bin, "--batch", f"--mode={self.mode}",
                       "--stdout", "--stderr", wbt_rel]
                if prefix:
                    cmd = list(prefix) + cmd
                proc = subprocess.Popen(
                    cmd, cwd=str(self.sid_dir), env=env,
                    stdout=self.webots_log, stderr=subprocess.STDOUT,
                    start_new_session=True)
                log(f"webots started pid={proc.pid} mode={self.mode} "
                    f"renderer={renderer} cmd={' '.join(cmd[:3])}")
                return proc

            self.webots = launch_webots(self.renderer, self.renderer_prefix)
            webots_started_at = time.monotonic()
            runtime_fallback = False
            self.buf.set_ready(worker=True)
            self.buf.set_worker_heartbeat(time.time_ns())
        except Exception as exc:
            log(f"failed to start simulation: {exc}")
            self.cleanup_children()
            return 1

        log("running")
        exit_code = 0
        last_heartbeat = 0.0
        try:
            hardware_start_timeout = float(
                os.environ.get("FOGSIM_HARDWARE_START_TIMEOUT", "5") or 5.0)
        except Exception:
            hardware_start_timeout = 5.0
        hardware_start_timeout = max(1.0, hardware_start_timeout)
        hardware_frame_seen = False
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
            if self.renderer == "hardware" and not runtime_fallback:
                try:
                    if self.buf.processed.read().meta.valid:
                        hardware_frame_seen = True
                except Exception:
                    pass
                if (not hardware_frame_seen
                        and time.monotonic() - webots_started_at
                        >= hardware_start_timeout):
                    log(f"hardware webots produced no frames in "
                        f"{hardware_start_timeout:g}s; falling back to software renderer")
                    _stop_process_group(self.webots, term_wait=1.0,
                                        force_group=True)
                    self.renderer = "software"
                    self.renderer_prefix = []
                    self.renderer_note = "runtime fallback after hardware startup stall"
                    self.write_session_json()
                    self.webots = launch_webots("software", [])
                    webots_started_at = time.monotonic()
                    runtime_fallback = True
                    continue
            rc = self.webots.poll()
            if rc is not None:
                if self.should_stop():
                    log("webots exited during stop")
                    break
                if (self.renderer == "hardware" and not runtime_fallback
                        and time.monotonic() - webots_started_at < 8.0):
                    log(f"hardware webots exited early rc={rc}; "
                        "falling back to software renderer")
                    _stop_process_group(self.webots, term_wait=1.0,
                                        force_group=True)
                    self.renderer = "software"
                    self.renderer_prefix = []
                    self.renderer_note = "runtime fallback after hardware failure"
                    self.write_session_json()
                    self.webots = launch_webots("software", [])
                    webots_started_at = time.monotonic()
                    runtime_fallback = True
                    continue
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

