"""Session gateway (protocol v2): local Unix sockets + optional external TCP.

Each active session gets ``/dev/shm/fogsim/<sid>/api.sock``. An optional TCP
listener (``FOGSIM_TCP_API=1``, default port 31000) lets MCU/Loongson boards
connect with a per-session ``api_token``. One connection per session; JPEG-only
GET_FB; optional PUT_PROC debug image return channel; ERROR text frames.
Reads/writes only the session state buffer (via portal BufferPool).
"""

from __future__ import annotations

import asyncio
import math
import os
import socket
import struct
import time
from typing import Dict, List, Optional, Set, Tuple

from . import buffers
from .sessions import SessionManager
from worker.state import (
    FMT_JPEG, MODE_COLOR, MODE_GRAY, USER_CAPACITY, FrameMeta, StateBuffer,
    validate_cam_config,
)

PROTO_VERSION = 2
MAX_PAYLOAD = 4 * 1024 * 1024
HEADER = struct.Struct("<BBBBI")
FB_HEADER = struct.Struct("<IHHBBBBQI")  # 24 bytes; capture_ns at offset 12
IMU_PAYLOAD = struct.Struct("<ffffffQ")  # 32 bytes
CAM_INIT_STRUCT = struct.Struct("<HHBBH")  # 8 bytes

TYPE_HELLO = 0x00
TYPE_SET_SERVO = 0x01
TYPE_SET_MOTORSPEED = 0x02
TYPE_GET_FB = 0x10
TYPE_GET_IMU = 0x11
TYPE_CAM_INIT = 0x12
TYPE_PUT_PROC = 0x13
TYPE_FB = 0x81
TYPE_IMU = 0x82
TYPE_ERROR = 0x8F
TYPE_CAM_INIT_OK = 0x92


class _ProtocolViolation(Exception):
    def __init__(self, message: str, close: bool = True):
        self.message = message
        self.close = close
        super().__init__(message)


async def send_frame(writer: asyncio.StreamWriter, msg_type: int, payload: bytes = b"") -> None:
    writer.write(HEADER.pack(msg_type, 0, 0, 0, len(payload)) + payload)
    await writer.drain()


async def send_error(writer: asyncio.StreamWriter, text: str) -> None:
    await send_frame(writer, TYPE_ERROR, text.encode("ascii", errors="replace"))


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    header = await reader.readexactly(8)
    msg_type, _, _, _, payload_len = HEADER.unpack(header)
    if payload_len > MAX_PAYLOAD:
        raise _ProtocolViolation("BAD_LEN", close=True)
    payload = await reader.readexactly(payload_len) if payload_len else b""
    return msg_type, payload


def jpeg_dimensions(data: bytes) -> Optional[Tuple[int, int, int]]:
    """Parse JPEG SOF dimensions; returns (width, height, components) or None."""
    if len(data) < 4 or data[0:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        return None
    i = 2
    n = len(data)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                   0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while i < n - 1:
        if data[i] != 0xFF:
            return None
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return None
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:
            return None
        if i + 2 > n:
            return None
        seglen = int.from_bytes(data[i:i + 2], "big")
        if seglen < 2 or i + seglen > n:
            return None
        if marker in sof_markers:
            if seglen < 8:
                return None
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            comps = data[i + 7]
            if width <= 0 or height <= 0:
                return None
            return width, height, comps
        i += seglen
    return None


class GatewayServer:
    """Per-session Unix-socket gateway.

    Each active session gets ``<FOGSIM_SHM_DIR>/<sid>/api.sock``. The socket
    path itself identifies the session; the HELLO session marker is optional
    but must match the sid when provided.
    """

    def __init__(self, sessions: SessionManager, host: Optional[str] = None,
                 port: Optional[int] = None,
                 tcp_enabled: Optional[bool] = None):
        self.sessions = sessions
        self.tcp_host = host or os.environ.get("FOGSIM_API_HOST", "0.0.0.0")
        raw_port = port if port is not None else os.environ.get(
            "FOGSIM_API_PORT", "31000")
        try:
            self.tcp_port = int(raw_port)
        except (TypeError, ValueError):
            self.tcp_port = 31000
        if tcp_enabled is None:
            raw = os.environ.get("FOGSIM_TCP_API", "1").strip().lower()
            tcp_enabled = raw not in ("0", "false", "no", "off")
        self.tcp_enabled = bool(tcp_enabled)
        self._tcp_server: Optional[asyncio.AbstractServer] = None
        self._servers: Dict[str, asyncio.AbstractServer] = {}
        self._paths: Dict[str, str] = {}
        self._clients: Set[asyncio.StreamWriter] = set()
        self._session_conns: Set[str] = set()
        self._tasks: Set[asyncio.Task] = set()
        self._last_push: Dict[str, float] = {}
        self._push_times: Dict[str, List[float]] = {}
        self._proc_seq: Dict[str, int] = {}
        self._reconcile_task: Optional[asyncio.Task] = None
        self._closing = False

    @property
    def bound_port(self) -> int:
        if self._tcp_server and self._tcp_server.sockets:
            return int(self._tcp_server.sockets[0].getsockname()[1])
        return int(self.tcp_port)

    def note_session_reset(self, sid: str) -> None:
        """Reset clears the algo-view signal until a fresh PUT_PROC arrives."""
        self._last_push.pop(sid, None)
        self._push_times.pop(sid, None)
        self._proc_seq.pop(sid, None)

    def _prune_pushes(self, sid: str, now: float) -> List[float]:
        times = self._push_times.get(sid, [])
        times = [t for t in times if now - t <= 2.0]
        self._push_times[sid] = times
        return times

    def algo_stats(self, sid: str, timeout_ms: int = 1000) -> Dict[str, object]:
        now = time.monotonic()
        connected = sid in self._session_conns
        last = self._last_push.get(sid)
        age_ms = None if last is None else max(0.0, (now - last) * 1000.0)
        times = self._prune_pushes(sid, now)
        fps = 0.0
        if len(times) >= 2 and times[-1] > times[0]:
            fps = (len(times) - 1) / (times[-1] - times[0])
        has_signal = bool(connected and age_ms is not None and age_ms <= timeout_ms)
        return {
            "has_signal": has_signal, "connected": connected,
            "age_ms": None if age_ms is None else round(age_ms, 1),
            "timeout_ms": int(timeout_ms), "fps": round(fps, 2),
        }

    @property
    def socket_paths(self) -> Dict[str, str]:
        return dict(self._paths)

    async def _reconcile_loop(self, interval: float = 0.05) -> None:
        try:
            while not self._closing:
                await asyncio.sleep(interval)
                try:
                    await self._reconcile_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass

    async def _reconcile_once(self) -> None:
        rows = self.sessions.active_sessions()
        desired = {r["id"] for r in rows if r["status"] in ("starting", "running", "paused")}
        for sid in list(self._servers):
            if sid not in desired:
                await self._drop_session(sid)
        for sid in desired:
            if sid not in self._servers:
                try:
                    await self._ensure_session(sid)
                except Exception:
                    continue

    async def _ensure_session(self, sid: str) -> None:
        path = buffers.api_socket_for(sid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        server = await asyncio.start_unix_server(
            lambda r, w, s=sid: self._spawn_client(r, w, s), path=path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self._servers[sid] = server
        self._paths[sid] = path

    async def _drop_session(self, sid: str) -> None:
        server = self._servers.pop(sid, None)
        path = self._paths.pop(sid, None)
        if server is not None:
            server.close()
            try:
                await server.wait_closed()
            except Exception:
                pass
        if path:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            except OSError:
                pass

    async def start(self) -> None:
        self._closing = False
        await self._reconcile_once()
        if self.tcp_enabled:
            self._tcp_server = await asyncio.start_server(
                self._spawn_tcp_client, self.tcp_host, self.tcp_port)
        self._reconcile_task = asyncio.create_task(self._reconcile_loop())

    def _spawn_client(self, reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter, sid: str) -> None:
        task = asyncio.create_task(self.handle_connection(reader, writer, sid))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _spawn_tcp_client(self, reader: asyncio.StreamReader,
                          writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self.handle_tcp_connection(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        self._closing = True
        task = self._reconcile_task
        self._reconcile_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if self._tcp_server is not None:
            self._tcp_server.close()
            try:
                await self._tcp_server.wait_closed()
            except Exception:
                pass
            self._tcp_server = None
        for sid in list(self._servers):
            await self._drop_session(sid)
        for w in list(self._clients):
            try:
                w.close()
            except Exception:
                pass
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _validate_hello(self, payload: bytes, sid: str) -> tuple[str, str]:
        if len(payload) < 2:
            return "", "BAD_LEN"
        proto_ver = payload[0]
        marker_len = payload[1]
        if len(payload) != 2 + marker_len:
            return "", "BAD_LEN"
        if proto_ver != PROTO_VERSION:
            return "", "BAD_VERSION"
        if marker_len > 64:
            return "", "BAD_LEN"
        try:
            marker = payload[2:].decode("utf-8")
        except UnicodeDecodeError:
            return "", "BAD_SESSION"
        if marker and marker != sid:
            return "", "BAD_SESSION"
        return marker, ""

    @staticmethod
    def _validate_hello_tcp(payload: bytes) -> tuple[str, str]:
        if len(payload) < 2:
            return "", "BAD_LEN"
        proto_ver = payload[0]
        token_len = payload[1]
        if len(payload) != 2 + token_len:
            return "", "BAD_LEN"
        if proto_ver != PROTO_VERSION:
            return "", "BAD_VERSION"
        if token_len < 1 or token_len > 64:
            return "", "BAD_TOKEN"
        try:
            token = payload[2:].decode("utf-8")
        except UnicodeDecodeError:
            return "", "BAD_TOKEN"
        allowed = ("abcdefghijklmnopqrstuvwxyz"
                   "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
        if any(ch not in allowed for ch in token):
            return "", "BAD_TOKEN"
        return token, ""

    @staticmethod
    def _configure_tcp_socket(writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if sock is None:
            return
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass

    async def handle_tcp_connection(self, reader: asyncio.StreamReader,
                                    writer: asyncio.StreamWriter) -> None:
        self._configure_tcp_socket(writer)
        self._clients.add(writer)
        sid: Optional[str] = None
        try:
            try:
                msg_type, payload = await asyncio.wait_for(
                    read_frame(reader), timeout=5.0)
            except asyncio.TimeoutError:
                return
            except _ProtocolViolation as exc:
                await send_error(writer, exc.message)
                return
            except asyncio.IncompleteReadError:
                return
            if msg_type != TYPE_HELLO:
                await send_error(writer, "BAD_STATE")
                return
            token, err = self._validate_hello_tcp(payload)
            if err:
                await send_error(writer, err)
                return
            row = self.sessions.get_active_by_api_token(token)
            if row is None or row["status"] in ("stopping", "stopped", "failed"):
                await send_error(writer, "BAD_TOKEN")
                return
            if row["status"] == "starting":
                await send_error(writer, "NOT_READY")
                return
            sid = row["id"]
            if sid in self._session_conns:
                await send_error(writer, "BUSY")
                return
            buf: Optional[StateBuffer]
            try:
                buf = self.sessions.pool.get(
                    row["id"], self.sessions.state_path(row["id"]))
            except Exception:
                await send_error(writer, "NOT_READY")
                return
            self._session_conns.add(sid)
            self.note_session_reset(sid)
            await send_frame(writer, TYPE_HELLO, b"")
            await self._serve_commands(reader, writer, sid, buf)
        except (ConnectionError, BrokenPipeError, asyncio.CancelledError):
            pass
        except Exception:
            try:
                await send_error(writer, "INTERNAL")
            except Exception:
                pass
        finally:
            if sid is not None:
                self._session_conns.discard(sid)
                self._last_push.pop(sid, None)
                self._push_times.pop(sid, None)
                self._proc_seq.pop(sid, None)
            self._clients.discard(writer)
            try:
                writer.close()
            except Exception:
                pass
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def handle_connection(self, reader: asyncio.StreamReader,
                                writer: asyncio.StreamWriter, sid: str) -> None:
        self._clients.add(writer)
        buf: Optional[StateBuffer] = None
        try:
            try:
                msg_type, payload = await asyncio.wait_for(read_frame(reader), timeout=5.0)
            except asyncio.TimeoutError:
                return
            except _ProtocolViolation as exc:
                await send_error(writer, exc.message)
                return
            except asyncio.IncompleteReadError:
                return
            if msg_type != TYPE_HELLO:
                await send_error(writer, "BAD_STATE")
                return
            marker, err = self._validate_hello(payload, sid)
            if err:
                await send_error(writer, err)
                return
            row = self.sessions.get_by_sid(sid)
            if row is None or row["status"] in ("stopping", "stopped", "failed"):
                await send_error(writer, "BAD_SESSION")
                return
            if row["status"] == "starting":
                await send_error(writer, "NOT_READY")
                return
            if sid in self._session_conns:
                await send_error(writer, "BUSY")
                return
            try:
                buf = self.sessions.pool.get(row["id"], self.sessions.state_path(row["id"]))
            except Exception:
                await send_error(writer, "NOT_READY")
                return
            self._session_conns.add(sid)
            self.note_session_reset(sid)
            await send_frame(writer, TYPE_HELLO, b"")

            await self._serve_commands(reader, writer, sid, buf)
        except (ConnectionError, BrokenPipeError, asyncio.CancelledError):
            pass
        except Exception:
            try:
                await send_error(writer, "INTERNAL")
            except Exception:
                pass
        finally:
            self._session_conns.discard(sid)
            self._last_push.pop(sid, None)
            self._push_times.pop(sid, None)
            self._proc_seq.pop(sid, None)
            self._clients.discard(writer)
            try:
                writer.close()
            except Exception:
                pass
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _serve_commands(self, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter, sid: str,
                              buf: StateBuffer) -> None:
        while True:
            try:
                msg_type, payload = await read_frame(reader)
            except asyncio.IncompleteReadError:
                break
            except _ProtocolViolation as exc:
                await send_error(writer, exc.message)
                break
            if msg_type == TYPE_HELLO:
                await send_error(writer, "BAD_STATE")
                break
            if msg_type == TYPE_SET_SERVO:
                if len(payload) != 4:
                    await send_error(writer, "BAD_LEN")
                    break
                (servo,) = struct.unpack("<f", payload)
                if math.isfinite(servo):
                    buffers.apply_input(buf, servo_deg=servo)
                continue
            if msg_type == TYPE_SET_MOTORSPEED:
                if len(payload) != 8:
                    await send_error(writer, "BAD_LEN")
                    break
                left, right = struct.unpack("<ff", payload)
                if math.isfinite(left) and math.isfinite(right):
                    buffers.apply_input(buf, left_mps=left, right_mps=right)
                continue
            if msg_type == TYPE_GET_FB:
                if len(payload) != 0:
                    await send_error(writer, "BAD_LEN")
                    break
                await self._handle_get_fb(writer, buf)
                continue
            if msg_type == TYPE_GET_IMU:
                if len(payload) != 0:
                    await send_error(writer, "BAD_LEN")
                    break
                await self._handle_get_imu(writer, buf)
                continue
            if msg_type == TYPE_CAM_INIT:
                if len(payload) != CAM_INIT_STRUCT.size:
                    await send_error(writer, "BAD_LEN")
                    break
                width, height, mode, quality, _rsv = CAM_INIT_STRUCT.unpack(payload)
                err = validate_cam_config(buf.layout.raw_w, buf.layout.raw_h,
                                          int(width), int(height), int(mode),
                                          int(quality))
                if err:
                    await send_error(writer, "BAD_CONFIG")
                    continue
                try:
                    buf.write_cam_config_request(int(width), int(height),
                                                 int(mode), int(quality))
                    try:
                        buf.fb.invalidate(buf.reset_epoch(), 0)
                    except Exception:
                        pass
                except Exception:
                    await send_error(writer, "INTERNAL")
                    continue
                await send_frame(writer, TYPE_CAM_INIT_OK, CAM_INIT_STRUCT.pack(
                    int(width), int(height), int(mode), int(quality), 0))
                continue
            if msg_type == TYPE_PUT_PROC:
                err = self._handle_put_proc(sid, buf, payload)
                if err:
                    await send_error(writer, err)
                continue
            if msg_type in (TYPE_FB, TYPE_IMU, TYPE_ERROR, TYPE_CAM_INIT_OK):
                await send_error(writer, "BAD_STATE")
                break
            await send_error(writer, "UNKNOWN_TYPE")

    async def _handle_get_fb(self, writer: asyncio.StreamWriter, buf: StateBuffer) -> None:
        try:
            frame = buf.fb.read()
        except Exception:
            await send_error(writer, "NO_FRAME")
            return
        m = frame.meta
        pixels = frame.pixels
        if (not m.valid or m.format != FMT_JPEG or not pixels
                or len(pixels) != int(m.bytes)):
            await send_error(writer, "NO_FRAME")
            return
        if len(pixels) > 2 * 1024 * 1024:
            await send_error(writer, "NO_FRAME")
            return
        header = FB_HEADER.pack(
            int(m.seq) & 0xFFFFFFFF, int(m.width), int(m.height),
            FMT_JPEG, int(m.mode), int(m.quality), 0,
            int(m.capture_ns), len(pixels))
        await send_frame(writer, TYPE_FB, header + pixels)

    def _handle_put_proc(self, sid: str, buf: StateBuffer,
                         payload: bytes) -> str:
        """Validate and store an optional lower-controller processed JPEG.

        Returns "" on success or an error text to send without closing.
        """
        if not sid:
            return "BAD_STATE"
        if len(payload) < 24:
            return "BAD_IMAGE"
        try:
            (seq, width, height, fmt, mode, quality, _rsv,
             capture_ns, nbytes) = FB_HEADER.unpack_from(payload, 0)
        except Exception:
            return "BAD_IMAGE"
        jpeg = payload[24:]
        if fmt != FMT_JPEG or int(nbytes) != len(jpeg) or not jpeg:
            return "BAD_IMAGE"
        if len(jpeg) > USER_CAPACITY:
            return "BAD_IMAGE"
        if width <= 0 or height <= 0:
            return "BAD_IMAGE"
        if width > buf.layout.raw_w or height > buf.layout.raw_h:
            return "BAD_IMAGE"
        if mode not in (MODE_COLOR, MODE_GRAY):
            return "BAD_IMAGE"
        dims = jpeg_dimensions(jpeg)
        if dims is None:
            return "BAD_IMAGE"
        jw, jh, comps = dims
        if jw != int(width) or jh != int(height):
            return "BAD_IMAGE"
        if (mode == MODE_GRAY and comps != 1) or (mode == MODE_COLOR and comps != 3):
            return "BAD_IMAGE"
        try:
            new_seq = self._proc_seq.get(sid, 0) + 1
            meta = FrameMeta(
                epoch=buf.reset_epoch(), seq=new_seq, capture_ns=int(capture_ns),
                width=int(width), height=int(height), format=FMT_JPEG, valid=1,
                bytes=len(jpeg), mode=int(mode), quality=int(quality))
            buf.user.write(meta, jpeg)
            self._proc_seq[sid] = new_seq
        except Exception:
            return "BAD_IMAGE"
        now = time.monotonic()
        self._last_push[sid] = now
        times = self._prune_pushes(sid, now)
        times.append(now)
        self._push_times[sid] = times
        return ""

    async def _handle_get_imu(self, writer: asyncio.StreamWriter, buf: StateBuffer) -> None:
        try:
            s = buf.read_imu()
        except Exception:
            await send_error(writer, "NO_FRAME")
            return
        if not s.valid:
            await send_error(writer, "NO_FRAME")
            return
        payload = IMU_PAYLOAD.pack(s.ax, s.ay, s.az, s.gx, s.gy, s.gz, int(s.ts_ns))
        await send_frame(writer, TYPE_IMU, payload)

