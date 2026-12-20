#!/usr/bin/env python3
"""Unit tests for RepetierWebSocketProtocol (plain Python, no Qt/Cura needed).

    python tools/test_protocol.py
"""
import json
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import RepetierWebSocketProtocol as P  # noqa: E402


def server_frame(opcode, payload, fin=True):
    """Unmasked frame as a server would send it."""
    return P.encodeFrame(opcode, payload, mask=False, fin=fin)


def unmask_client_frame(frame):
    length = frame[1] & 0x7F
    offset = 2
    if length == 126:
        length = struct.unpack("!H", frame[2:4])[0]
        offset = 4
    elif length == 127:
        length = struct.unpack("!Q", frame[2:10])[0]
        offset = 10
    assert frame[1] & 0x80, "client frames must be masked"
    key = frame[offset:offset + 4]
    data = frame[offset + 4:offset + 4 + length]
    return frame[0] & 0x0F, bytes(b ^ key[i % 4] for i, b in enumerate(data))


class ProtocolTests(unittest.TestCase):
    def test_client_frames_masked_all_lengths(self):
        for size in (0, 5, 125, 126, 65535, 65536, 300000):
            payload = os.urandom(size)
            opcode, data = unmask_client_frame(P.encodeFrame(P.OP_TEXT, payload))
            self.assertEqual(opcode, P.OP_TEXT)
            self.assertEqual(data, payload, size)

    def test_decoder_byte_by_byte(self):
        msg = json.dumps({"callback_id": 3, "data": {"x": "y" * 500}}).encode()
        stream = server_frame(P.OP_TEXT, msg)
        decoder = P.FrameDecoder()
        out = []
        for b in stream:
            out += decoder.feed(bytes([b]))
        self.assertEqual(out, [(P.OP_TEXT, msg)])

    def test_large_message_64bit_length(self):
        msg = b"a" * 200000
        out = P.FrameDecoder().feed(server_frame(P.OP_TEXT, msg))
        self.assertEqual(out, [(P.OP_TEXT, msg)])

    def test_fragmented_with_interleaved_ping(self):
        decoder = P.FrameDecoder()
        stream = (server_frame(P.OP_TEXT, b"hel", fin=False)
                  + server_frame(P.OP_PING, b"p")
                  + server_frame(P.OP_CONTINUATION, b"lo", fin=False)
                  + server_frame(P.OP_CONTINUATION, b"!", fin=True))
        self.assertEqual(decoder.feed(stream), [(P.OP_PING, b"p"), (P.OP_TEXT, b"hello!")])

    def test_several_messages_in_one_read(self):
        stream = server_frame(P.OP_TEXT, b"1") + server_frame(P.OP_TEXT, b"22") + server_frame(P.OP_TEXT, b"3")[:2]
        decoder = P.FrameDecoder()
        self.assertEqual(decoder.feed(stream), [(P.OP_TEXT, b"1"), (P.OP_TEXT, b"22")])
        self.assertEqual(decoder.feed(b"3"), [(P.OP_TEXT, b"3")])

    def test_handshake_accept(self):
        # Example from RFC 6455 section 1.3
        self.assertEqual(P.expectedAccept("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
        request, key = P.buildHandshake("printer.local", 3344, "/socket/?lang=en")
        self.assertIn(b"Host: printer.local:3344\r\n", request)
        header = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  "Sec-WebSocket-Accept: %s" % P.expectedAccept(key)).encode()
        P.verifyHandshake(header, key)
        with self.assertRaises(P.WebSocketProtocolError):
            P.verifyHandshake(b"HTTP/1.1 403 Forbidden\r\n", key)

    def test_socket_path_escapes_key(self):
        path = P.buildSocketPath("/", api_key="a+b/c", lang="en")
        self.assertEqual(path, "/socket/?lang=en&apikey=a%2Bb%2Fc")
        self.assertTrue(P.buildSocketPath("/repetier").startswith("/repetier/socket/"))

    def test_messages(self):
        events = P.parseMessage('{"callback_id":-1,"data":[{"event":"temp","printer":"T","data":{"id":0,"T":20}}],"eventList":true}')
        self.assertEqual(events["kind"], "events")
        self.assertEqual(events["events"][0]["printer"], "T")
        reply = P.parseMessage('{"callback_id":7,"data":{"permissionDenied":true},"session":"abc"}')
        self.assertEqual((reply["kind"], reply["callback_id"], reply["session"]), ("reply", 7, "abc"))
        self.assertTrue(P.isPermissionDenied(reply["data"]))
        cb, text = P.RepetierMessages().buildRequest("ping", printer="T")
        self.assertEqual(json.loads(text), {"action": "ping", "data": {}, "printer": "T", "callback_id": cb})

    def test_login_hash(self):
        import hashlib
        inner = hashlib.md5(b"userpw").hexdigest()
        self.assertEqual(P.loginPasswordHash("S", "user", "pw"), hashlib.md5(("S" + inner).encode()).hexdigest())

    def test_rejects_reserved_bits(self):
        with self.assertRaises(P.WebSocketProtocolError):
            P.FrameDecoder().feed(bytes([0xC1, 0x00]))  # RSV1 set (compression not negotiated)


if __name__ == "__main__":
    unittest.main(verbosity=2)
