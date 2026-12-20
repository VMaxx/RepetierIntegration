#!/usr/bin/env python3
# Copyright (c) 2026 Shane Bumpurs
# RepetierWebSocket is released under the terms of the AGPLv3 or higher.

"""Exercise the plugin's websocket protocol code against a live Repetier-Server.

Uses only the Python standard library plus RepetierWebSocketProtocol.py, so it runs outside Cura.

    python tools/ws_probe.py 192.168.1.250            # no key: handshake + loginRequired only
    python tools/ws_probe.py 192.168.1.250 --key-prompt --seconds 15

With --key-prompt the API key is read without echo and is never printed. The probe lists the
printers, fetches stateList, and prints the server events (temp, state, job...) it receives.
"""

import argparse
import getpass
import json
import os
import socket
import ssl
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import RepetierWebSocketProtocol as P  # noqa: E402


def short(value, limit=160):
    text = json.dumps(value, separators=(",", ":"))
    return text if len(text) <= limit else text[:limit] + "..."


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("host")
    parser.add_argument("--port", type=int, default=3344)
    parser.add_argument("--https", action="store_true")
    parser.add_argument("--key-prompt", action="store_true", help="ask for the API key (not echoed)")
    parser.add_argument("--seconds", type=float, default=8.0, help="how long to listen for events")
    args = parser.parse_args()

    api_key = getpass.getpass("API key (not shown): ").strip() if args.key_prompt else ""

    sock = socket.create_connection((args.host, args.port), timeout=5)
    if args.https:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        sock = context.wrap_socket(sock, server_hostname=args.host)

    path = P.buildSocketPath("/", api_key=api_key)
    request, key = P.buildHandshake(args.host, args.port, path, {"User-Agent": "RepetierWebSocket-probe"}, secure=args.https)
    sock.sendall(request)

    buffer = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            print("Connection closed during handshake")
            return 1
        buffer += chunk
        split = P.splitHandshakeResponse(buffer)
        if split:
            header, rest = split
            break
    P.verifyHandshake(header, key)
    print("Handshake OK:", header.split(b"\r\n")[0].decode())

    decoder = P.FrameDecoder()
    messages = P.RepetierMessages()
    session = ""
    pending = {}
    event_counts = {}

    def send(action, data=None, printer=""):
        callback_id, text = messages.buildRequest(action, data, printer)
        pending[callback_id] = action
        sock.sendall(P.encodeFrame(P.OP_TEXT, text.encode("utf-8")))

    def handle(raw):
        nonlocal session
        for opcode, payload in decoder.feed(raw):
            if opcode == P.OP_PING:
                sock.sendall(P.encodeFrame(P.OP_PONG, payload))
                continue
            if opcode == P.OP_CLOSE:
                print("Server closed the socket", payload[:2].hex(), payload[2:].decode("utf-8", "replace"))
                raise SystemExit(0)
            if opcode != P.OP_TEXT:
                continue
            msg = P.parseMessage(payload.decode("utf-8"))
            if msg["session"] and msg["session"] != session:
                session = msg["session"]
                print("Session established (%d chars)" % len(session))
            if msg["kind"] == "events":
                for event in msg["events"]:
                    name = event.get("event")
                    event_counts[name] = event_counts.get(name, 0) + 1
                    if event_counts[name] <= 3:
                        print("EVENT %-18s printer=%-10s %s" % (name, event.get("printer", ""), short(event.get("data"))))
            else:
                action = pending.pop(msg["callback_id"], "?")
                if action == "ping":
                    continue
                denied = " (permission denied)" if P.isPermissionDenied(msg["data"]) else ""
                print("REPLY %-12s%s %s" % (action, denied, short(msg["data"], 400)))

    if rest:
        handle(rest)
    send("listPrinter")
    send("stateList", {"includeHistory": False})

    sock.settimeout(0.25)
    end = time.time() + args.seconds
    next_ping = 0.0
    while time.time() < end:
        if time.time() >= next_ping:
            send("ping")
            next_ping = time.time() + 1.0
        try:
            data = sock.recv(65536)
        except socket.timeout:
            continue
        if not data:
            print("Socket closed by server")
            break
        handle(data)

    print("Event totals:", event_counts)
    try:
        sock.sendall(P.encodeFrame(P.OP_CLOSE, P.closePayload(1000)))
    except OSError:
        pass
    sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
