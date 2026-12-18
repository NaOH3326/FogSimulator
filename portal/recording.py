"""Server-side FFmpeg recording from the processed Camera View slot."""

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
from typing import Any, Dict, List, Optional


class RecordingError(RuntimeError):
    pass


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


class Recording:
    def __init__(self, manager, sid: str, buf, *, fps: float,
                 max_duration: float, max_bytes: int,
                 ffmpeg_bin: Optional[str] = None):
        self.manager = manager
        self.sid = sid
        self.buf = buf
        self.width = int(buf.layout.proc_w)
        self.height = int(buf.layout.proc_h)
        self.fps = float(fps)
        self.max_duration = float(max_duration)
        self.max_bytes = int(max_bytes)
        self.ffmpeg_bin = ffmpeg_bin or os.environ.get("FOGSIM_FFMPEG") or shutil.which("ffmpeg")
        self.sdir = manager.session_dir(sid)
        self.rdir = self.sdir / "recordings"
        self.name = ""
        self.path: Optional[Path] = None
        self.meta_path: Optional[Path] = None
        self.log_path: Optional[Path] = None
        self.proc: Optional[subprocess.Popen] = None
        self._log_fh = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._started_wall = 0.0
        self._started_mono = 0.0
        self._finished_wall: Optional[float] = None
        self.frames = 0
        self.error: Optional[str] = None
        self.ffmpeg_rc: Optional[int] = None
        self._finalized = False

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._finalized

    def start(self) -> Dict[str, Any]:
        if self.width <= 0 or self.height <= 0:
            raise RecordingError("camera frame is not ready")
        if not self.ffmpeg_bin or not Path(self.ffmpeg_bin).exists():
            raise RecordingError("ffmpeg is not installed")
        self.rdir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self.name = f"rec_{stamp}_{secrets.token_hex(3)}.mp4"
        self.path = self.rdir / self.name
        self.meta_path = self.rdir / (self.name + ".json")
        self.log_path = self.rdir / (self.name + ".log")
        self._started_wall = time.time()
        self._started_mono = time.monotonic()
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
        except OSError as exc:
            self._close_log()
            raise RecordingError(f"failed to start ffmpeg: {exc}")
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name=f"fogsim-record-{self.sid}")
        self._thread.start()
        self._write_meta("active")
        return self.info()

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
        expected = self.width * self.height * 3
        interval = 1.0 / self.fps
        next_t = time.monotonic()
        last_size_check = next_t
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - self._started_mono >= self.max_duration:
                    self.error = "max duration reached"
                    break
                try:
                    frame = self.buf.processed.read()
                    m = frame.meta
                    if (m.valid and len(frame.pixels) == expected
                            and int(m.width) == self.width
                            and int(m.height) == self.height):
                        key = (int(m.epoch), int(m.seq))
                        if key != last_key:
                            last_pixels = bytes(frame.pixels)
                            last_key = key
                except Exception:
                    pass
                if last_pixels is None:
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
                            self.error = "max recording size reached"
                            break
                    except OSError:
                        pass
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
        if self.error is None and self.ffmpeg_rc not in (None, 0):
            self.error = f"ffmpeg exited with code {self.ffmpeg_rc}"
        if self.error is None and self.frames <= 0:
            self.error = "no camera frames recorded"
        if self.error is not None and self.frames <= 0:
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
            "name": self.name, "sid": self.sid, "status": status,
            "width": self.width, "height": self.height, "fps": self.fps,
            "frames": self.frames, "bytes": size, "duration_ms": duration_ms,
            "error": self.error, "ffmpeg_rc": self.ffmpeg_rc,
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


class RecordingManager:
    def __init__(self, sessions):
        self.sessions = sessions
        self._active: Dict[str, Recording] = {}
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
        rec = Recording(
            self.sessions, sid, buf,
            fps=float(fps) if fps is not None else recording_fps(),
            max_duration=(float(max_duration) if max_duration is not None
                          else recording_max_duration()),
            max_bytes=int(max_bytes) if max_bytes is not None else recording_max_bytes())
        info = rec.start()
        with self._mu:
            self._active[sid] = rec
        return info

    def stop(self, sid: str, timeout: float = 6.0) -> Optional[Dict[str, Any]]:
        with self._mu:
            rec = self._active.pop(sid, None)
        if rec is None:
            return None
        rec.stop(timeout=timeout)
        return rec.info()

    def active(self, sid: str) -> Optional[Dict[str, Any]]:
        with self._mu:
            rec = self._active.get(sid)
            if rec is not None and rec.active:
                return rec.info()
        return None

    def list(self, sid: str) -> List[Dict[str, Any]]:
        rdir = self.sessions.session_dir(sid) / "recordings"
        items: List[Dict[str, Any]] = []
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
        active = self.active(sid)
        if active is not None and not any(
                i.get("name") == active.get("name") for i in items):
            active["url"] = f"/s/{sid}/recordings/{active['name']}"
            items.insert(0, active)
        items.sort(key=lambda i: i.get("started_at") or 0, reverse=True)
        return items

    def stop_all(self) -> None:
        with self._mu:
            items = list(self._active.items())
            self._active.clear()
        for _, rec in items:
            try:
                rec.stop()
            except Exception:
                pass

