# Repetier Integration (WebSocket)
# Version 6.0

Cura plugin for printing directly to [Repetier-Server](https://www.repetier-server.com/) and
monitoring the print. It is based on the RepetierIntegration plugin, which started as a copy of
Cura's OctoPrint plugin.

This edition talks to Repetier-Server over its **websocket API**. Temperatures, printer state and
job events are pushed by the server instead of being polled over HTTP every 2 seconds.
See [changelog.md](changelog.md) for what changed and [WEBSOCKET.md](WEBSOCKET.md) for how it
works.

> **Install either this plugin or the HTTP "Repetier Integration" plugin, not both.** They
> register the same "Connect Repetier" action and print devices. Both read the same per-printer
> settings (address, Repetier printer, API key, webcam options), so you can switch between them
> without setting your printers up again.

Requirements
----
- Cura 5.0 or newer (tested with Cura 5.14.1).
- Repetier-Server with the websocket API (tested with Repetier-Server Pro 2.0.3).
- A Repetier-Server API key. Use the server's own key from *Global Settings → Connectivity →
  API Key*, or a user's personal key with permission for the printers you want to use.

What uses the websocket
----
| Function | Transport |
|---|---|
| Temperatures, printer state | Websocket: one snapshot, then live `temp` / `state` events |
| Job progress | Websocket: `listPrinter` every 2 s plus job start/finish/stop events |
| Pause, resume, stop, G-code commands | Websocket (HTTP fallback while the socket is down) |
| Sending a print (G-code upload) | HTTP (Repetier only accepts uploads over HTTP) |
| Webcam stream | HTTP (MJPEG) |
| API key check in the Connect Repetier dialog | HTTP |

Installation
----
1. Close Cura.
2. If the HTTP plugin is installed, move its `RepetierIntegration` folder out of the plugins
   folder. Keep it if you want to switch back.
3. Copy this folder into the `plugins` folder inside Cura's configuration folder, as
   `plugins/RepetierWebSocket/RepetierWebSocket`. Help → Show Configuration Folder in Cura opens
   it; on Windows it is `%APPDATA%\cura\<version>\plugins`.

   ```powershell
   New-Item -ItemType Directory -Force "$env:APPDATA\cura\5.14\plugins\RepetierWebSocket\RepetierWebSocket" | Out-Null
   Copy-Item -Path ".\*" -Destination "$env:APPDATA\cura\5.14\plugins\RepetierWebSocket\RepetierWebSocket" -Recurse -Force
   ```
4. Start Cura.

To switch back to the HTTP plugin, close Cura, remove the `RepetierWebSocket` folder from
`plugins`, and put `RepetierIntegration` back.

How to use
----
- Make sure Repetier-Server is up and running.
- In Cura, open Manage Printers, select your printer, and click "Connect Repetier".
- Click **Add** and fill in the IP address and port (Repetier-Server uses plain HTTP on port
  3344 by default). Only tick "Use HTTPS" under "Show security options (advanced)" if your
  server really serves HTTPS on that port.
- Click **Get Printers** and choose your Repetier printer in the **Printer** drop-down. Click OK.
- Select the instance and paste the API key. Paste only the key itself (36 characters); the
  dialog shows "Checking the API key with Repetier…" and then accepts it.
- Click **Connect** to link the instance to the current Cura printer. The linked instance is
  shown in bold.
- Optional: webcam rotation and flip, "Automatically start print job after uploading", and
  "Store print job and print".
- The Monitor tab now shows live temperatures and job progress. Choose "Print with Repetier" to
  send a print.

Several printers on one Repetier-Server each get their own instance (with a unique name) and
their own Cura printer. A printer that is offline in Repetier-Server shows as "offline" in Cura;
it does not affect the other printers.

To change the API key later, select the instance, enter the new key, and click **Save** once it
validates. Use **Edit** first if the server address changed.

Troubleshooting
----
- **"The API key is not valid"**: the server rejected the key (HTTP 203 or `permissionDenied`).
  Copy the key again from Repetier-Server and make sure nothing else was pasted with it.
  If it is a user's personal key, check that the user has permission for that printer.
- **"Repetier is not available"**: check the address and port, and that "Use HTTPS" matches the
  server.
- **"Repetier on … does not allow access to print"** in the Monitor tab: the websocket was
  refused. Check the API key saved for that Cura printer.
- **Logs**: Help → Show Configuration Folder → `cura.log`. Lines starting with
  `Repetier websocket` show the socket connecting, logging in and reconnecting.
- **Testing outside Cura**: `tools/ws_probe.py` connects to the server with the same code the
  plugin uses and prints what it receives. The API key is read without echo and never printed:

  ```powershell
  py -3 tools\ws_probe.py 192.168.1.250 --key-prompt --seconds 15
  ```

  `tools/test_protocol.py` runs the unit tests for the websocket code.

Known limitations
----
- Renaming a Cura printer can lose its link to the Repetier instance (a Cura issue). Use Connect
  Repetier to link it again.
- Job progress is still requested every 2 seconds, over the websocket, because Repetier-Server
  has no progress event.
