"""Server-side FFmpeg recording of Free View, Camera View and Algo View.

One "Start Recording" creates three synchronized per-view mp4 files in the
same recording group; users choose which view file to download.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from worker.state import FMT_JPEG


class RecordingError(RuntimeError):
    pass


VIEWS = (
    ("free", "Free View"),
    ("cam", "Camera View"),
    ("algo", "下位机回传"),
)


def recording_fps() -> float:
    try:
        value = float(os.environ.get("FOGSIM_RECORDING_FPS", "") or 15.0)
    except Exception:
        return 15.0
    return max(1.0, min(60.0, value))


def recording_max_duration() -> float:
    try:
        value = float(os.environ.get("FOGSIM_RECORDING_MAX_DURATION", "") or 120.0)
    except Exception:
        return 120.0
    return max(1.0, value)


def recording_max_bytes() -> int:
    try:
        value = int(os.environ.get("FOGSIM_RECORDING_MAX_BYTES", "")
                    or (200 * 1024 * 1024))
    except Exception:
        return 200 * 1024 * 1024
    return max(1024 * 1024, value)


class RgbSlotSource:
    kind = "rgb"

    def __init__(self, slot, label: str, view: str):
        self.slot = slot
        self.label = label
        self.view = view
        self.width = int(slot.width)
        self.height = int(slot.height)

    def read(self) -> Optional[Tuple[Tuple[int, int], int, int, bytes]]:
        try:
            fr = self.slot.read()
        except Exception:
            return None
        m = fr.meta
        w, h = int(m.width), int(m.height)
        if not m.valid or w != self.width or h != self.height:
            return None
        if len(fr.pixels) != w * h * 3:
            return None
        return (int(m.epoch), int(m.seq)), w, h, bytes(fr.pixels)


class JpegSlotSource:
    kind = "jpeg"

    def __init__(self, slot, label: str, view: str):
        self.slot = slot
        self.label = label
        self.view = view
        self.width = 0
        self.height = 0

    def read(self) -> Optional[Tuple[Tuple[int, int], int, int, bytes]]:
        try:
            fr = self.slot.read()
        except Exception:
            return None
        m = fr.meta
        if (not m.valid or int(m.format) != FMT_JPEG or not fr.pixels
                or len(fr.pixels) != int(m.bytes)):
            return None
        try:
            img = cv2.imdecode(
                np.frombuffer(fr.pixels, dtype=np.uint8), cv2.IMREAD_COLOR)
        except Exception:
            return None
        if img is None:
            return None
        h, w = int(img.shape[0]), int(img.shape[1])
        if w <= 0 or h <= 0:
            return None
        if self.width == 0:
            self.width, self.height = w, h
        elif w != self.width or h != self.height:
            img = cv2.resize(img, (self.width, self.height),
                             interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        return ((int(m.epoch), int(m.seq)), self.width, self.height, rgb.tobytes())


class Recording:
    def __init__(self, manager, sid: str, source, *, group: str,
                 fps: float, max_duration: float, max_bytes: int,
                 ffmpeg_bin: Optional[str] = None):
        self.manager = manager
        self.sid = sid
        self.source = source
        self.label = source.label
        self.view = source.view
        self.kind = source.kind
        self.group = group
        self.fps = float(fps)
        self.max_duration = float(max_duration)
        self.max_bytes = int(max_bytes)
        self.ffmpeg_bin = ffmpeg_bin or os.environ.get("FOGSIM_FFMPEG") or shutil.which("ffmpeg")
        self.sdir = manager.session_dir(sid)
        self.rdir = self.sdir / "recordings"
        self.name = f"{group}_{self.label}.mp4"
        self.path: Optional[Path] = None
        self.meta_path: Optional[Path] = None
        self.log_path: Optional[Path] = None
        self.proc: Optional[subprocess.Popen] = None
        self._log_fh = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.width = int(getattr(source, "width", 0) or 0)
        self.height = int(getattr(source, "height", 0) or 0)
        self._ffmpeg_started = False
        self._started_wall = 0.0
        self._started_mono = 0.0
        self._finished_wall: Optional[float] = None
        self.frames = 0
        self.error: Optional[str] = None
        self.limit_reason: Optional[str] = None
        self.ffmpeg_rc: Optional[int] = None
        self._finalized = False

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._finalized

    def start(self) -> Dict[str, Any]:
        if not self.ffmpeg_bin or not Path(self.ffmpeg_bin).exists():
            raise RecordingError("ffmpeg is not installed")
        self.rdir.mkdir(parents=True, exist_ok=True)
        self.path = self.rdir / self.name
        self.meta_path = self.rdir / (self.name + ".json")
        self.log_path = self.rdir / (self.name + ".log")
        self._started_wall = time.time()
        self._started_mono = time.monotonic()
        if self.kind == "rgb" and self.width > 0 and self.height > 0:
            self._start_ffmpeg(self.width, self.height)
        self._thread = threading.Thread(
            target=self._loop, daemon=True,
            name=f"fogsim-record-{self.sid}-{self.label}")
        self._thread.start()
        self._write_meta("active")
        return self.info()

    def _start_ffmpeg(self, width: int, height: int) -> None:
        self.width, self.height = int(width), int(height)
        self._log_fh = open(self.log_path, "wb", buffering=0)
        cmd = [
            str(self.ffmpeg_bin), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{self.width}x{self.height}", "-r", f"{self.fps:g}",
            "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(self.path),
        ]
        try:
            self.proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=self._log_fh, start_new_session=True, close_fds=True)
            self._ffmpeg_started = True
        except OSError as exc:
            self._close_log()
            raise RecordingError(f"failed to start ffmpeg: {exc}")

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    def _loop(self) -> None:
        last_pixels: Optional[bytes] = None
        last_key = None
        interval = 1.0 / self.fps
        next_t = time.monotonic()
        last_size_check = next_t
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - self._started_mono >= self.max_duration:
                    self.limit_reason = "max duration reached"
                    break
                try:
                    frame = self.source.read()
                except Exception:
                    frame = None
                if frame is not None:
                    key, w, h, pixels = frame
                    if key != last_key:
                        if not self._ffmpeg_started:
                            self._start_ffmpeg(w, h)
                            self._write_meta("active")
                        if w == self.width and h == self.height:
                            last_pixels = pixels
                            last_key = key
                if last_pixels is None or not self._ffmpeg_started:
                    if self._stop.wait(0.02):
                        break
                    next_t = max(next_t, time.monotonic())
                    continue
                delay = next_t - time.monotonic()
                if delay > 0 and self._stop.wait(delay):
                    break
                if self.proc is None or self.proc.stdin is None:
                    self.error = "ffmpeg process missing"
                    break
                try:
                    self.proc.stdin.write(last_pixels)
                    self.frames += 1
                except (BrokenPipeError, ValueError, OSError) as exc:
                    self.error = f"ffmpeg pipe closed: {exc}"
                    break
                next_t += interval
                now = time.monotonic()
                if next_t < now - interval * 2:
                    next_t = now
                if now - last_size_check >= 1.0:
                    last_size_check = now
                    try:
                        if self.path and self.path.exists() and \
                                self.path.stat().st_size > self.max_bytes:
                            self.limit_reason = "max recording size reached"
                            break
                    except OSError:
                        pass
        except Exception as exc:
            self.error = f"recorder failed: {exc}"
        finally:
            self._finish()

    def _finish(self) -> None:
        self._stop.set()
        self._finished_wall = time.time()
        proc = self.proc
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            try:
                self.ffmpeg_rc = int(proc.wait(timeout=5.0))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    self.ffmpeg_rc = int(proc.wait(timeout=2.0))
                except Exception:
                    self.ffmpeg_rc = -signal.SIGKILL
            except Exception:
                self.ffmpeg_rc = -1
        self._close_log()
        if not self._ffmpeg_started:
            self.error = "no signal frames received"
        elif self.error is None and self.ffmpeg_rc not in (None, 0):
            self.error = f"ffmpeg exited with code {self.ffmpeg_rc}"
        if self.error is None and self.frames <= 0:
            self.error = "no camera frames recorded"
        if self.frames <= 0:
            try:
                if self.path and self.path.exists():
                    self.path.unlink()
            except OSError:
                pass
        try:
            if self.error is None and self.log_path and self.log_path.exists():
                self.log_path.unlink()
        except OSError:
            pass
        self._finalized = True
        self._write_meta("stopped" if self.error is None else "error")

    def stop(self, timeout: float = 6.0) -> None:
        self._stop.set()
        th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=timeout)
        if not self._finalized:
            self._finish()

    def _meta(self, status: str) -> Dict[str, Any]:
        try:
            size = self.path.stat().st_size if self.path and self.path.exists() else 0
        except OSError:
            size = 0
        duration_ms = None
        if self._started_mono:
            end = self._finished_wall or time.time()
            duration_ms = int(max(0.0, end - self._started_wall) * 1000)
        return {
            "name": self.name, "sid": self.sid, "group": self.group,
            "label": self.label, "view": self.view, "status": status,
            "width": self.width, "height": self.height, "fps": self.fps,
            "frames": self.frames, "bytes": size, "duration_ms": duration_ms,
            "error": self.error, "limit_reason": self.limit_reason,
            "ffmpeg_rc": self.ffmpeg_rc,
            "started_at": self._started_wall, "finished_at": self._finished_wall,
        }

    def _write_meta(self, status: str) -> None:
        if not self.meta_path:
            return
        try:
            tmp = self.meta_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._meta(status), indent=2), encoding="utf-8")
            os.replace(tmp, self.meta_path)
        except OSError:
            pass

    def info(self) -> Dict[str, Any]:
        if self._finalized:
            return self._meta("stopped" if self.error is None else "error")
        return self._meta("active")


class RecordingGroup:
    def __init__(self, group: str, recordings: List[Recording]):
        self.group = group
        self.recordings = recordings

    @property
    def active(self) -> bool:
        return any(rec.active for rec in self.recordings)

    def info(self) -> Dict[str, Any]:
        return {"group": self.group,
                "recordings": [rec.info() for rec in self.recordings]}

    def stop(self, timeout: float = 6.0) -> Dict[str, Any]:
        for rec in self.recordings:
            rec.stop(timeout=timeout)
        return self.info()


VIEW_ORDER = {"free": 0, "cam": 1, "algo": 2}


class RecordingManager:
    def __init__(self, sessions):
        self.sessions = sessions
        self._active: Dict[str, RecordingGroup] = {}
        self._mu = threading.Lock()

    def _require_active_session(self, sid: str):
        row = self.sessions.get_active_by_sid(sid)
        if row is None:
            raise RecordingError("no active session")
        return row

    def start(self, sid: str, *, fps: Optional[float] = None,
              max_duration: Optional[float] = None,
              max_bytes: Optional[int] = None) -> Dict[str, Any]:
        self._require_active_session(sid)
        with self._mu:
            active = self._active.get(sid)
            if active is not None and active.active:
                return active.info()
        buf = self.sessions._open_buffer(sid)
        if buf is None:
            raise RecordingError("state buffer not ready")
        group = time.strftime("rec_%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)
        sources = [
            RgbSlotSource(buf.free, "free", "Free View"),
            RgbSlotSource(buf.processed, "cam", "Camera View"),
            JpegSlotSource(buf.user, "algo", "下位机回传"),
        ]
        recs = [
            Recording(
                self.sessions, sid, src, group=group,
                fps=float(fps) if fps is not None else recording_fps(),
                max_duration=(float(max_duration) if max_duration is not None
                              else recording_max_duration()),
                max_bytes=(int(max_bytes) if max_bytes is not None
                           else recording_max_bytes()))
            for src in sources
        ]
        started: List[Recording] = []
        try:
            for rec in recs:
                rec.start()
                started.append(rec)
        except Exception:
            for rec in started:
                try:
                    rec.stop(timeout=2.0)
                except Exception:
                    pass
            raise
        rg = RecordingGroup(group, recs)
        with self._mu:
            self._active[sid] = rg
        return rg.info()

    def stop(self, sid: str, timeout: float = 6.0) -> Optional[Dict[str, Any]]:
        with self._mu:
            rg = self._active.pop(sid, None)
        if rg is None:
            return None
        return rg.stop(timeout=timeout)

    def active(self, sid: str) -> Optional[Dict[str, Any]]:
        with self._mu:
            rg = self._active.get(sid)
            if rg is not None and rg.active:
                return rg.info()
        return None

    def list(self, sid: str) -> List[Dict[str, Any]]:
        rdir = self.sessions.session_dir(sid) / "recordings"
        items: List[Dict[str, Any]] = []
        seen = set()
        if rdir.is_dir():
            for path in sorted(rdir.glob("*.mp4.json")):
                try:
                    meta = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                name = str(meta.get("name") or path.name[:-5])
                if not (rdir / name).is_file():
                    continue
                meta["url"] = f"/s/{sid}/recordings/{name}"
                items.append(meta)
                seen.add(name)
        active = self.active(sid)
        if active is not None:
            for meta in active.get("recordings", []):
                name = meta.get("name")
                if not name or name in seen:
                    continue
                path = rdir / str(name)
                if not path.is_file():
                    continue
                rec = dict(meta)
                rec["url"] = f"/s/{sid}/recordings/{name}"
                items.append(rec)
                seen.add(name)
        items.sort(
            key=lambda i: (
                -(i.get("started_at") or 0),
                VIEW_ORDER.get(str(i.get("label") or ""), 9)))
        return items

    def stop_all(self) -> None:
        with self._mu:
            groups = list(self._active.items())
            self._active.clear()
        for _, rg in groups:
            try:
                rg.stop()
            except Exception:
                pass




