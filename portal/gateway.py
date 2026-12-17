"""Fixed-port asyncio TCP gateway (DESIGN §5, §8.5).

One connection per token; HELLO(token) handshake; 4 API messages; ERROR text
frames. Reads/writes only the session state buffer (via portal BufferPool).
"""

from __future__ import annotations

import asyncio
import math
import socket
import struct
from typing import Optional, Set

from . import buffers
from .sessions import SessionManager
from .validation import TOKEN_RE
from worker.state import StateBuffer

MAX_PAYLOAD = 4 * 1024 * 1024
HEADER = struct.Struct("<BBBBI")
FB_HEADER = struct.Struct("<IHHBBBBQI")  # 24 bytes; capture_ns at offset 12
IMU_PAYLOAD = struct.Struct("<ffffffQ")  # 32 bytes

TYPE_HELLO = 0x00
TYPE_SET_SERVO = 0x01
TYPE_SET_MOTORSPEED = 0x02
TYPE_GET_FB = 0x10
TYPE_GET_IMU = 0x11
TYPE_FB = 0x81
TYPE_IMU = 0x82
TYPE_ERROR = 0x8F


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


def _configure_socket(writer: asyncio.StreamWriter) -> None:
    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        pass


class GatewayServer:
    def __init__(self, sessions: SessionManager, host: str = "0.0.0.0", port: int = 31000):
        self.sessions = sessions
        self.host = host
        self.port = int(port)
        self._server: Optional[asyncio.AbstractServer] = None
        self._clients: Set[asyncio.StreamWriter] = set()
        self._token_conns: Set[str] = set()
        self._tasks: Set[asyncio.Task] = set()

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._spawn_client, self.host, self.port)

    def _spawn_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self.handle_connection(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:
                pass
            self._server = None
        for w in list(self._clients):
            try:
                w.close()
            except Exception:
                pass
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _validate_hello(self, payload: bytes) -> tuple[str, str]:
        if len(payload) < 2:
            return "", "BAD_LEN"
        proto_ver = payload[0]
        token_len = payload[1]
        if len(payload) != 2 + token_len:
            return "", "BAD_LEN"
        if token_len < 1 or token_len > 64:
            return "", "BAD_TOKEN"
        try:
            token = payload[2:].decode("utf-8")
        except UnicodeDecodeError:
            return "", "BAD_TOKEN"
        if not TOKEN_RE.fullmatch(token):
            return "", "BAD_TOKEN"
        if proto_ver != 1:
            return "", "BAD_VERSION"
        return token, ""

    async def handle_connection(self, reader: asyncio.StreamReader,
                                writer: asyncio.StreamWriter) -> None:
        _configure_socket(writer)
        self._clients.add(writer)
        token: Optional[str] = None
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
            tok, err = self._validate_hello(payload)
            if err:
                await send_error(writer, err)
                return
            row = self.sessions.get_active_by_token(tok)
            if row is None or row["status"] in ("stopping", "stopped", "failed"):
                await send_error(writer, "BAD_TOKEN")
                return
            if row["status"] == "starting":
                await send_error(writer, "NOT_READY")
                return
            if tok in self._token_conns:
                await send_error(writer, "BUSY")
                return
            try:
                buf = self.sessions.pool.get(row["id"], self.sessions.state_path(row["id"]))
            except Exception:
                await send_error(writer, "NOT_READY")
                return
            self._token_conns.add(tok)
            token = tok
            await send_frame(writer, TYPE_HELLO, b"")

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
                if msg_type in (TYPE_FB, TYPE_IMU, TYPE_ERROR):
                    await send_error(writer, "BAD_STATE")
                    break
                await send_error(writer, "UNKNOWN_TYPE")
        except (ConnectionError, BrokenPipeError, asyncio.CancelledError):
            pass
        except Exception:
            try:
                await send_error(writer, "INTERNAL")
            except Exception:
                pass
        finally:
            if token is not None:
                self._token_conns.discard(token)
            self._clients.discard(writer)
            try:
                writer.close()
            except Exception:
                pass
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_get_fb(self, writer: asyncio.StreamWriter, buf: StateBuffer) -> None:
        try:
            frame = buf.processed.read()
        except Exception:
            await send_error(writer, "NO_FRAME")
            return
        m = frame.meta
        if not m.valid:
            await send_error(writer, "NO_FRAME")
            return
        pixels = frame.pixels
        if len(pixels) != int(m.width) * int(m.height) * 3:
            await send_error(writer, "NO_FRAME")
            return
        header = FB_HEADER.pack(
            int(m.seq) & 0xFFFFFFFF, int(m.width), int(m.height),
            0, 0, 0, 0, int(m.capture_ns), len(pixels))
        await send_frame(writer, TYPE_FB, header + pixels)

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

