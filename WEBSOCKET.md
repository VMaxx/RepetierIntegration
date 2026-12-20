# Repetier Integration — WebSocket edition

This folder is a copy of `RepetierIntegration` that talks to Repetier-Server over its
**websocket API** instead of polling the REST API. Install **either** this plugin **or** the
HTTP `RepetierIntegration` plugin, not both: they register the same machine action and output
devices, and they share the same per-machine settings (`repetier_api_key`, `repetier_id`, ...),
so you can switch between them without reconfiguring printers.

## What uses what

| Function | HTTP plugin | This plugin |
|---|---|---|
| Printer status, temperatures | `stateList` HTTP poll every 2 s | `stateList` once, then live `temp` / `state` events |
| Job progress | `listPrinter` HTTP poll every 2 s | `listPrinter` over the open socket every 2 s, plus `jobStarted` / `jobFinished` / `jobKilled` events |
| Webcam URL, SD support | `getPrinterConfig` (HTTP) | `getPrinterConfig` over the socket, plus `config` events |
| G-code commands, pause / resume / stop | HTTP | websocket (`send`, `continueJob`, `stopJob`); HTTP fallback while the socket is down |
| G-code upload | HTTP multipart | HTTP multipart (Repetier only accepts uploads over HTTP) |
| Webcam stream | MJPEG over HTTP | unchanged |
| "Connect Repetier" key check | HTTP | unchanged (one-off request) |

Authentication: the API key goes on the socket URL (`/socket/?apikey=...`). If the server still
asks for a login (`loginRequired` event) and a user name/password is set under
*Show security options (advanced)*, the plugin logs in with
`MD5(session + MD5(login + password))`, as the Repetier API describes. The socket sends a `ping`
every second (the server drops silent sockets) and reconnects with back-off if it drops.

Cura does not ship `QtWebSockets` or a Python websocket library, so the plugin includes a small
RFC 6455 client:

- `RepetierWebSocketProtocol.py`: handshake, frame encoding/decoding and the Repetier JSON
  envelope. Plain Python, no Qt, unit tested.
- `RepetierWebSocket.py`: the Qt wrapper (`QTcpSocket` / `QSslSocket` on Cura's event loop):
  ping, reconnect, login, reply callbacks, `eventReceived` signal.
- `RepetierOutputDevice.py`: uses the socket for status, events and commands.

## Testing outside Cura

```
py -3 tools/test_protocol.py                                   # unit tests
py -3 tools/ws_probe.py 192.168.1.250                          # handshake only (expects loginRequired)
py -3 tools/ws_probe.py 192.168.1.250 --key-prompt --seconds 15  # with API key (not echoed)
```

The probe prints the printer list, the `stateList` reply, and the first few events of each kind
(for example `temp`), which shows exactly what the plugin receives.

## Installing in Cura

1. Close Cura.
2. Move `%APPDATA%\cura\5.14\plugins\RepetierIntegration` out of the plugins folder.
3. Copy this folder to `%APPDATA%\cura\5.14\plugins\RepetierWebSocket\RepetierWebSocket`.
4. Start Cura. `cura.log` lines starting with `Repetier websocket` show the connection.
