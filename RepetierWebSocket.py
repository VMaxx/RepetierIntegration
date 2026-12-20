# Copyright (c) 2026 Shane Bumpurs
# RepetierWebSocket is released under the terms of the AGPLv3 or higher.

##  Qt websocket client for Repetier-Server, built on QTcpSocket / QSslSocket.
#
#   Cura does not bundle QtWebSockets, so this wraps the transport-independent protocol code in
#   RepetierWebSocketProtocol.py with Qt sockets that live on Cura's main event loop (no threads).
#
#   Behaviour, following the Repetier-Server API and its demo client:
#     * authenticates with the API key on the socket URL (&apikey=...); if the server still asks
#       for a login ("loginRequired") and a user name/password is configured, logs in with
#       MD5(session + MD5(login + password));
#     * sends {"action":"ping"} every second (the server drops sockets that stay silent) and
#       reconnects if too many pings go unanswered;
#     * matches replies to requests by callback_id and emits server events as eventReceived;
#     * reconnects automatically with a growing delay (capped) until close() is called.

from typing import Any, Callable, Dict, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtNetwork import QAbstractSocket, QSslSocket, QTcpSocket

from UM.Logger import Logger

from . import RepetierWebSocketProtocol as P

ReplyCallback = Callable[[Any], None]

PING_INTERVAL_MS = 1000
MAX_OPEN_PINGS = 10
CONNECT_TIMEOUT_MS = 10000
RECONNECT_MIN_MS = 500
RECONNECT_MAX_MS = 10000


class RepetierWebSocket(QObject):
    # Emitted once the socket is open and authenticated (or no authentication is required).
    connected = pyqtSignal()
    # Emitted when an open socket goes away; a reconnect is scheduled unless close() was called.
    disconnected = pyqtSignal()
    # Human readable reason when connecting or authenticating fails.
    errorOccurred = pyqtSignal(str)
    # The server refused our credentials (bad/limited API key, or failed login).
    authenticationFailed = pyqtSignal(str)
    # (event name, printer slug, payload)
    eventReceived = pyqtSignal(str, str, object)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._host = ""
        self._port = 3344
        self._path = "/"
        self._secure = False
        self._api_key = ""
        self._login = ""
        self._password = ""
        self._user_agent = "RepetierWebSocket"
        self._basic_auth = b""

        self._socket = None  # type: Optional[QTcpSocket]
        self._handshake_key = ""
        self._handshake_buffer = b""
        self._handshake_done = False
        self._decoder = P.FrameDecoder()
        self._messages = P.RepetierMessages()
        self._callbacks = {}  # type: Dict[int, Optional[ReplyCallback]]
        self._session = ""
        self._ready = False
        self._wanted = False
        self._open_pings = 0
        self._login_sent = False
        self._login_required = False

        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(PING_INTERVAL_MS)
        self._ping_timer.timeout.connect(self._sendPing)

        self._connect_timer = QTimer(self)
        self._connect_timer.setSingleShot(True)
        self._connect_timer.setInterval(CONNECT_TIMEOUT_MS)
        self._connect_timer.timeout.connect(self._onConnectTimeout)

        self._reconnect_delay = RECONNECT_MIN_MS
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._openSocket)

    # ---------------------------------------------------------------- configuration / public API

    def configure(self, host: str, port: int, path: str = "/", secure: bool = False, api_key: str = "",
                  login: str = "", password: str = "", user_agent: str = "", basic_auth: bytes = b"") -> None:
        self._host = host
        self._port = port
        self._path = path or "/"
        self._secure = secure
        self._api_key = api_key
        self._login = login
        self._password = password
        if user_agent:
            self._user_agent = user_agent
        self._basic_auth = basic_auth or b""

    def setApiKey(self, api_key: str) -> None:
        if api_key == self._api_key:
            return
        self._api_key = api_key
        if self._wanted:
            # The key is part of the socket URL, so reconnect to apply it.
            Logger.log("d", "Repetier websocket: API key changed, reconnecting")
            self._resetSocket()
            self._scheduleReconnect(immediately = True)

    def isReady(self) -> bool:
        return self._ready

    def session(self) -> str:
        return self._session

    def open(self) -> None:
        self._wanted = True
        if self._socket is None and not self._reconnect_timer.isActive():
            self._openSocket()

    def close(self) -> None:
        self._wanted = False
        self._reconnect_timer.stop()
        was_ready = self._ready
        if self._socket is not None and self._handshake_done:
            try:
                self._socket.write(P.encodeFrame(P.OP_CLOSE, P.closePayload(1000)))
                self._socket.flush()
            except RuntimeError:
                pass
        self._resetSocket()
        if was_ready:
            self.disconnected.emit()

    ##  Send a Repetier websocket command. on_reply receives the reply's "data" (it is not called
    #   when the socket drops first). Returns False if the socket is not ready.
    def send(self, action: str, data: Optional[Dict[str, Any]] = None, printer: str = "",
             on_reply: Optional[ReplyCallback] = None) -> bool:
        if not self._handshake_done or self._socket is None:
            return False
        if not self._ready and action not in ("login", "ping"):
            return False
        callback_id, text = self._messages.buildRequest(action, data, printer)
        self._callbacks[callback_id] = on_reply
        self._socket.write(P.encodeFrame(P.OP_TEXT, text.encode("utf-8")))
        return True

    # ---------------------------------------------------------------- socket lifecycle

    def _openSocket(self) -> None:
        if not self._wanted or not self._host:
            return
        self._resetSocket()
        if self._secure:
            socket = QSslSocket(self)
            socket.setPeerVerifyMode(QSslSocket.PeerVerifyMode.VerifyNone)  # self-signed certificates
            socket.encrypted.connect(self._onTransportReady)
        else:
            socket = QTcpSocket(self)
            socket.connected.connect(self._onTransportReady)
        socket.readyRead.connect(self._onReadyRead)
        socket.disconnected.connect(self._onSocketDisconnected)
        socket.errorOccurred.connect(self._onSocketError)
        self._socket = socket
        self._connect_timer.start()
        Logger.log("d", "Repetier websocket: connecting to %s:%d", self._host, self._port)
        if self._secure:
            socket.connectToHostEncrypted(self._host, self._port)
        else:
            socket.connectToHost(self._host, self._port)

    def _onTransportReady(self) -> None:
        if self._socket is None:
            return
        path = P.buildSocketPath(self._path, api_key = self._api_key)
        headers = {"User-Agent": self._user_agent}
        if self._basic_auth:
            headers["Authorization"] = self._basic_auth.decode("ascii", "ignore")
        request, self._handshake_key = P.buildHandshake(self._host, self._port, path, headers, secure = self._secure)
        self._socket.write(request)

    def _onReadyRead(self) -> None:
        socket = self._socket
        if socket is None:
            return
        data = bytes(socket.readAll())
        try:
            if not self._handshake_done:
                self._handshake_buffer += data
                split = P.splitHandshakeResponse(self._handshake_buffer)
                if split is None:
                    return
                header, data = split
                self._handshake_buffer = b""
                P.verifyHandshake(header, self._handshake_key)
                self._handshake_done = True
                self._open_pings = 0
                self._ping_timer.start()
                # Without a loginRequired event (no users, or API key accepted) we are ready as soon
                # as the first message arrives; probing with a ping makes that immediate.
                self.send("ping", on_reply = self._onFirstPingReply)
            for opcode, payload in self._decoder.feed(data):
                self._handleFrame(opcode, payload)
        except (P.WebSocketProtocolError, ValueError) as e:
            Logger.log("w", "Repetier websocket protocol error: %s", e)
            self.errorOccurred.emit(str(e))
            self._dropAndReconnect()

    def _handleFrame(self, opcode: int, payload: bytes) -> None:
        if self._socket is None:
            return
        if opcode == P.OP_PING:
            self._socket.write(P.encodeFrame(P.OP_PONG, payload))
            return
        if opcode == P.OP_CLOSE:
            Logger.log("d", "Repetier websocket: server closed the connection")
            self._dropAndReconnect()
            return
        if opcode != P.OP_TEXT:
            return
        message = P.parseMessage(payload.decode("utf-8"))
        if message["session"]:
            self._session = message["session"]
        if message["kind"] == "events":
            for event in message["events"]:
                self._handleEvent(event)
            return
        callback = self._callbacks.pop(message["callback_id"], None)
        data = message["data"]
        if callback is not None:
            try:
                callback(data)
            except Exception:
                Logger.logException("w", "Repetier websocket: reply handler failed")

    def _handleEvent(self, event: Dict[str, Any]) -> None:
        name = event.get("event", "")
        payload = event.get("data")
        if name == "loginRequired":
            if isinstance(payload, dict) and payload.get("session"):
                self._session = payload["session"]
            self._login_required = True
            self._ready = False
            self._doLogin()
            return
        if name == "userCredentials":
            self._markReady()
        self.eventReceived.emit(name, event.get("printer", "") or "", payload)

    def _doLogin(self) -> None:
        if self._login_sent:
            return
        if not (self._login and self._password):
            msg = "Repetier-Server requires a login and did not accept the API key"
            Logger.log("w", "Repetier websocket: %s", msg)
            self.authenticationFailed.emit(msg)
            return
        self._login_sent = True
        self.send("login", {"login": self._login, "password": P.loginPasswordHash(self._session, self._login, self._password)},
                  on_reply = self._onLoginReply)

    def _onLoginReply(self, data: Any) -> None:
        if isinstance(data, dict) and data.get("ok"):
            Logger.log("d", "Repetier websocket: logged in as %s", data.get("login", self._login))
            self._markReady()
        else:
            error = data.get("error", "Login failed") if isinstance(data, dict) else "Login failed"
            Logger.log("w", "Repetier websocket: login refused: %s", error)
            self.authenticationFailed.emit(str(error))

    ##  Reply to the probe ping sent right after the handshake. The server sends loginRequired
    #   (if it wants one) before answering anything, so if we got this far without that event the
    #   socket is authorised: either no users are defined or the API key was accepted.
    def _onFirstPingReply(self, data: Any) -> None:
        if self._login_required or P.isPermissionDenied(data):
            return
        self._markReady()

    def _markReady(self) -> None:
        if self._ready or not self._handshake_done:
            return
        self._ready = True
        self._connect_timer.stop()
        self._reconnect_delay = RECONNECT_MIN_MS
        Logger.log("d", "Repetier websocket: connected to %s:%d", self._host, self._port)
        self.connected.emit()

    def _sendPing(self) -> None:
        if not self._handshake_done:
            return
        if self._open_pings > MAX_OPEN_PINGS:
            Logger.log("w", "Repetier websocket: %d pings unanswered, reconnecting", self._open_pings)
            self._dropAndReconnect()
            return
        self._open_pings += 1
        self.send("ping", on_reply = self._onPingReply)

    def _onPingReply(self, _data: Any) -> None:
        self._open_pings = max(0, self._open_pings - 1)

    def _onConnectTimeout(self) -> None:
        if self._ready:
            return
        Logger.log("w", "Repetier websocket: timed out connecting to %s:%d", self._host, self._port)
        self.errorOccurred.emit("Timed out connecting to Repetier-Server")
        self._dropAndReconnect()

    def _onSocketError(self, error: QAbstractSocket.SocketError) -> None:
        if self._socket is None:
            return
        if error == QAbstractSocket.SocketError.RemoteHostClosedError and self._ready:
            return  # handled by _onSocketDisconnected
        message = self._socket.errorString()
        Logger.log("w", "Repetier websocket error (%s): %s", error, message)
        self.errorOccurred.emit(message)
        self._dropAndReconnect()

    def _onSocketDisconnected(self) -> None:
        if self._socket is None:
            return
        self._dropAndReconnect()

    def _dropAndReconnect(self) -> None:
        was_ready = self._ready
        self._resetSocket()
        if was_ready:
            self.disconnected.emit()
        self._scheduleReconnect()

    def _scheduleReconnect(self, immediately: bool = False) -> None:
        if not self._wanted:
            return
        delay = 0 if immediately else self._reconnect_delay
        self._reconnect_delay = min(self._reconnect_delay * 2, RECONNECT_MAX_MS)
        self._reconnect_timer.start(delay)

    def _resetSocket(self) -> None:
        self._ping_timer.stop()
        self._connect_timer.stop()
        socket = self._socket
        self._socket = None
        self._ready = False
        self._handshake_done = False
        self._handshake_buffer = b""
        self._decoder = P.FrameDecoder()
        self._callbacks = {}
        self._open_pings = 0
        self._login_sent = False
        self._login_required = False
        if socket is not None:
            try:
                socket.readyRead.disconnect(self._onReadyRead)
                socket.disconnected.disconnect(self._onSocketDisconnected)
                socket.errorOccurred.disconnect(self._onSocketError)
            except (TypeError, RuntimeError):
                pass
            socket.abort()
            socket.deleteLater()
