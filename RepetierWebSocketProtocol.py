# Copyright (c) 2026 Shane Bumpurs
# RepetierWebSocket is released under the terms of the AGPLv3 or higher.

##  Transport-independent pieces of the Repetier-Server websocket API.
#
#   Cura ships neither QtWebSockets nor a Python websocket library, so this module implements the
#   small subset of RFC 6455 the plugin needs (client handshake, text/binary/continuation frames,
#   ping/pong/close) plus the Repetier JSON request/event envelope. It deliberately has no Qt or
#   Cura imports so it can be unit tested and exercised against a live server with plain Python
#   (see tools/ws_probe.py). The Qt socket wrapper lives in RepetierWebSocket.py.
#
#   Repetier-Server API: https://www.repetier-server.com/manuals/programming/API/index.html

import base64
import hashlib
import json
import os
import struct
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

# Guard against a corrupt length field making us buffer forever. Repetier messages (even a
# stateList with full temperature history) are far below this.
MAX_MESSAGE_SIZE = 64 * 1024 * 1024


class WebSocketProtocolError(Exception):
    pass


##  Path (with query) of the Repetier websocket endpoint.
#   With an API key the socket is authenticated immediately; otherwise the server may send a
#   "loginRequired" event and expects a "login" request.
def buildSocketPath(base_path: str = "/", api_key: str = "", session: str = "", lang: str = "en") -> str:
    if not base_path.endswith("/"):
        base_path += "/"
    path = base_path + "socket/?lang=" + quote(lang)
    if session:
        path += "&sess=" + quote(session, safe="")
    if api_key:
        path += "&apikey=" + quote(api_key, safe="")
    return path


##  Build the HTTP upgrade request. Returns (request bytes, Sec-WebSocket-Key).
def buildHandshake(host: str, port: int, path: str, extra_headers: Optional[Dict[str, str]] = None, secure: bool = False) -> Tuple[bytes, str]:
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    default_port = 443 if secure else 80
    host_header = host if port == default_port else "%s:%d" % (host, port)
    lines = [
        "GET %s HTTP/1.1" % path,
        "Host: %s" % host_header,
        "Upgrade: websocket",
        "Connection: Upgrade",
        "Sec-WebSocket-Key: %s" % key,
        "Sec-WebSocket-Version: 13",
    ]
    for name, value in (extra_headers or {}).items():
        lines.append("%s: %s" % (name, value))
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"), key


def expectedAccept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")


##  Split a buffer into (response header bytes, remaining bytes) once the header is complete.
def splitHandshakeResponse(buffer: bytes) -> Optional[Tuple[bytes, bytes]]:
    end = buffer.find(b"\r\n\r\n")
    if end < 0:
        return None
    return buffer[:end], buffer[end + 4:]


##  Validate the server's upgrade response; raises WebSocketProtocolError with a useful message.
def verifyHandshake(header: bytes, key: str) -> None:
    text = header.decode("iso-8859-1")
    lines = text.split("\r\n")
    status = lines[0].split(" ", 2)
    if len(status) < 2 or status[1] != "101":
        raise WebSocketProtocolError("Server refused the websocket upgrade: %s" % lines[0])
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    if headers.get("upgrade", "").lower() != "websocket":
        raise WebSocketProtocolError("Upgrade header missing in websocket handshake response")
    if headers.get("sec-websocket-accept", "") != expectedAccept(key):
        raise WebSocketProtocolError("Invalid Sec-WebSocket-Accept in handshake response")


##  Encode one frame. Clients must mask every frame (RFC 6455 section 5.3).
def encodeFrame(opcode: int, payload: bytes = b"", mask: bool = True, fin: bool = True) -> bytes:
    header = bytearray()
    header.append((0x80 if fin else 0) | (opcode & 0x0F))
    length = len(payload)
    mask_bit = 0x80 if mask else 0
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header += struct.pack("!H", length)
    else:
        header.append(mask_bit | 127)
        header += struct.pack("!Q", length)
    if not mask:
        return bytes(header) + payload
    mask_key = os.urandom(4)
    return bytes(header) + mask_key + _applyMask(payload, mask_key)


def _applyMask(data: bytes, mask_key: bytes) -> bytes:
    if not data:
        return b""
    # XOR with the 4 byte key repeated; int.from_bytes keeps this fast for large payloads.
    repeated = (mask_key * (len(data) // 4 + 1))[:len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(repeated, "big")).to_bytes(len(data), "big")


##  Incremental frame decoder. feed() returns complete messages as (opcode, payload) tuples:
#   data messages are reassembled from fragments, control frames are returned as they arrive.
class FrameDecoder:
    def __init__(self) -> None:
        self._buffer = bytearray()
        self._fragments = bytearray()
        self._fragment_opcode = None  # type: Optional[int]

    def feed(self, data: bytes) -> List[Tuple[int, bytes]]:
        self._buffer += data
        messages = []  # type: List[Tuple[int, bytes]]
        while True:
            frame = self._nextFrame()
            if frame is None:
                return messages
            fin, opcode, payload = frame
            if opcode >= 0x8:  # control frame, never fragmented
                messages.append((opcode, payload))
                continue
            if opcode == OP_CONTINUATION:
                if self._fragment_opcode is None:
                    raise WebSocketProtocolError("Continuation frame without a starting frame")
                self._fragments += payload
            else:
                if self._fragment_opcode is not None:
                    raise WebSocketProtocolError("New data frame while a fragmented message is pending")
                self._fragment_opcode = opcode
                self._fragments = bytearray(payload)
            if len(self._fragments) > MAX_MESSAGE_SIZE:
                raise WebSocketProtocolError("Websocket message too large")
            if fin:
                messages.append((self._fragment_opcode, bytes(self._fragments)))
                self._fragment_opcode = None
                self._fragments = bytearray()

    def _nextFrame(self) -> Optional[Tuple[bool, int, bytes]]:
        buf = self._buffer
        if len(buf) < 2:
            return None
        fin = bool(buf[0] & 0x80)
        if buf[0] & 0x70:
            raise WebSocketProtocolError("Reserved bits set; extensions were not negotiated")
        opcode = buf[0] & 0x0F
        masked = bool(buf[1] & 0x80)
        length = buf[1] & 0x7F
        offset = 2
        if length == 126:
            if len(buf) < 4:
                return None
            length = struct.unpack("!H", bytes(buf[2:4]))[0]
            offset = 4
        elif length == 127:
            if len(buf) < 10:
                return None
            length = struct.unpack("!Q", bytes(buf[2:10]))[0]
            offset = 10
        if length > MAX_MESSAGE_SIZE:
            raise WebSocketProtocolError("Websocket frame too large (%d bytes)" % length)
        mask_key = b""
        if masked:  # servers should not mask, but tolerate it
            if len(buf) < offset + 4:
                return None
            mask_key = bytes(buf[offset:offset + 4])
            offset += 4
        if len(buf) < offset + length:
            return None
        payload = bytes(buf[offset:offset + length])
        del buf[:offset + length]
        if masked:
            payload = _applyMask(payload, mask_key)
        return fin, opcode, payload


def closePayload(code: int = 1000, reason: str = "") -> bytes:
    return struct.pack("!H", code) + reason.encode("utf-8")[:120]


##  Repetier JSON envelope. Requests: {"action", "data", "printer", "callback_id"}.
#   Replies carry the same positive callback_id; server events arrive with callback_id -1 and
#   a "data" list of {"event", "printer", "data"} objects.
class RepetierMessages:
    def __init__(self) -> None:
        self._callback_id = 0

    def nextCallbackId(self) -> int:
        self._callback_id += 1
        if self._callback_id > 1000000:
            self._callback_id = 1
        return self._callback_id

    def buildRequest(self, action: str, data: Optional[Dict[str, Any]] = None, printer: str = "", session: str = "") -> Tuple[int, str]:
        callback_id = self.nextCallbackId()
        message = {"action": action, "data": data if data is not None else {}, "printer": printer, "callback_id": callback_id}
        if session:
            message["session"] = session
        return callback_id, json.dumps(message, separators=(",", ":"))


##  Parse one server message. Returns a dict with "kind" = "events" or "reply":
#     events: {"kind": "events", "events": [ {"event", "printer", "data"}, ... ], "session"}
#     reply:  {"kind": "reply", "callback_id", "data", "session"}
def parseMessage(text: str) -> Dict[str, Any]:
    message = json.loads(text)
    if not isinstance(message, dict):
        raise WebSocketProtocolError("Unexpected websocket message: %r" % (text[:200],))
    session = message.get("session", "")
    callback_id = message.get("callback_id", -1)
    if callback_id is None or callback_id < 0:
        events = message.get("data", [])
        if not isinstance(events, list):
            events = []
        return {"kind": "events", "events": [e for e in events if isinstance(e, dict)], "session": session}
    return {"kind": "reply", "callback_id": callback_id, "data": message.get("data"), "session": session}


##  Repetier login password: MD5(session + MD5(login + password)), so the password never goes
#   over the wire in clear text.
def loginPasswordHash(session: str, login: str, password: str) -> str:
    inner = hashlib.md5((login + password).encode("utf-8")).hexdigest()
    return hashlib.md5((session + inner).encode("utf-8")).hexdigest()


def isPermissionDenied(data: Any) -> bool:
    return isinstance(data, dict) and bool(data.get("permissionDenied"))
