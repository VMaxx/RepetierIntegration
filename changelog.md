# Changelog

### v6.0 - WebSocket edition

This version is a separate plugin, "Repetier Integration (WebSocket)", installed in its own
`RepetierWebSocket` folder. It shares printer settings with the HTTP plugin (v5.x), but only one
of the two should be installed at a time. Tested with Repetier-Server Pro 2.0.3 and Cura 5.14.1.

#### Changed

- **Monitoring uses Repetier-Server's websocket API instead of HTTP polling.** The plugin opens
  one websocket per connected printer (`/socket/?apikey=...`), takes a single `stateList` and
  `getPrinterConfig` snapshot, and then updates from server events:
  - `temp`: hotend and bed temperatures, about once a second per sensor. Hotends are ids 0, 1, …;
    the heated bed is id 1000.
  - `state` and `config`: printer state and configuration changes (webcam URL, SD card).
  - `jobStarted`, `jobFinished`, `jobKilled`, `jobsChanged`, `printqueueChanged`,
    `printerListChanged`: refresh the job immediately instead of at the next poll.

  Job progress has no event, so `listPrinter` is still requested every 2 seconds, but over the
  open socket. Before, each 2-second poll was two HTTP requests, each authenticated again.
- **Commands go over the websocket:** G-code (`send`), pause (`@pause`), resume (`continueJob`)
  and stop (`stopJob`). The HTTP REST form is used as a fallback while the socket is down.
- **Printer state:** a printer that is offline or deactivated in Repetier-Server now shows as
  "offline" in Cura instead of "idle".

#### Added

- **A built-in websocket client.** Cura bundles neither QtWebSockets nor a Python websocket
  library, so the plugin includes a small RFC 6455 client:
  - `RepetierWebSocketProtocol.py`: handshake, framing and the Repetier JSON envelope. Plain
    Python with no Qt, so it can be tested outside Cura.
  - `RepetierWebSocket.py`: the Qt wrapper on `QTcpSocket`/`QSslSocket`. It sends a `ping` every
    second (the server drops silent sockets), reconnects with back-off, and matches replies to
    requests by `callback_id`.
- **Login fallback:** if the server still asks for a login (`loginRequired` event), the plugin
  logs in with the user name and password from "Show security options (advanced)". The password
  is sent as `MD5(session + MD5(login + password))`, as the Repetier API specifies.
- **Status texts:** "Reconnecting to Repetier on …" while the socket is re-established, and
  "Repetier on … is not reachable: …" with the socket's error.
- **Test tools:**
  - `tools/test_protocol.py`: unit tests for the websocket code.
  - `tools/ws_probe.py`: connects to a live server, optionally with an API key that is read
    without echo and never printed, and prints the replies and events it receives.
- `WEBSOCKET.md`: how the websocket edition is put together.

#### Unchanged

- G-code upload stays HTTP multipart, because Repetier-Server only accepts uploads over HTTP.
- The webcam MJPEG stream and the API key check in the Connect Repetier dialog are unchanged.

#### Fixed (also in the HTTP plugin)

- **A second printer on the same server would not accept a valid API key.** Repetier-Server 2.x
  sets an anonymous `session` cookie on every reply. Qt sent it back on later requests, and the
  server judged them by that not-logged-in session instead of the API key, answering HTTP 203.
  The first printer could be set up because there was no cookie yet. The plugin no longer stores
  or sends cookies, so the server only sees the API key.
- **Rejected keys were not recognised.** Repetier-Server 2.x rejects a key with HTTP 203, or with
  HTTP 200 and `{"permissionDenied": true}`, not with 401. The dialog now says "The API key is
  not valid". During printing and monitoring, the printer shows offline with "does not allow
  access to print" instead of a false "Connected", and uploads report the refusal.
- **One failing printer blocked the API key check for every other printer.** The dialog's
  "Repetier is not available" flag was never cleared after an error.
- **Late replies overwrote the current result.** A slow reply from a previously tested printer
  could replace the result for the printer being configured; such replies are now ignored.
- **A key check against an unreachable server hung for about 30 seconds** and showed the
  misleading "printer name hasn't been selected" message, or a blocking "Connection Timeout" box.
  The check now times out after 10 seconds. While it runs, the dialog says "Checking the API key
  with Repetier…"; if it fails, the dialog suggests checking the address, port and that
  "Use HTTPS" matches the server.
- **The Edit dialog's Printer drop-down showed the previously edited instance's printer**, and
  Save could store that wrong printer. It now selects the edited instance's own printer.

### v5.3 - API key changes and instance name collisions (Mick Mifsud)

- **Changing an API key required deleting and recreating the connection.** The "Connect" button
  disabled itself for the instance already linked to the active machine, and it is the only
  caller of `setApiKey()`. Once linked there was no way to persist a new key — the field would
  accept it and validate it green, then discard it. This bit when moving printers to a new
  Repetier server, where the key changes but everything else stays the same. The button now
  stays enabled whenever a key validates, and reads "Save" for the already-linked instance.
  (This reverses the v5.2 "Connect is disabled while viewing the already-linked instance"
  behaviour, which turned out to trade one setup dead-end for another.)
- **Duplicate instance names silently hijacked each other.** The instance name is the plugin's
  identity for a printer (`RepetierOutputDevice.getId()`), so adding a second instance under an
  existing name overwrote the first in `_instances` and in the `Repetier/manual_instances`
  preference, leaving two machines pointing at one device with whichever API key was written
  last. Most likely when the same printer names exist on two servers. The manual-instance
  dialog now shows a warning and disables "Ok" for a name already in use, `setManualInstance()`
  refuses the write server-side, and `addInstance()` logs and bails rather than replacing an
  existing entry.
- **Renaming a manual instance orphaned every machine linked to it**, because the machine's
  `repetier_instance_id` still pointed at the old name. `setManualInstance()` now takes the old
  name and rewrites the link on any affected machine stack before reconnecting.

- **Sending a print to a busy or offline printer crashed with `'Message' object has no attribute
  'replace'`** instead of showing why. `startPrint()` assigned `error_string = Message(...)` and
  then passed that `Message` as the *text* of another `Message`, whose constructor calls
  `text.replace()`. The traceback replaced the real notice ("The printer is offline. Unable to
  start a new job.") and its "Queue job" button. Present since v4.6.

### Removed

- `Repetier/keys_cache` and `getApiKey()`. The cache was written keyed by the Repetier printer
  *slug* but read back keyed by the *instance name*, so a lookup could never hit; `getApiKey()`
  had no caller (its QML call site was commented out). Slugs also repeat across servers, so
  entries collided. API keys live per machine profile in the `repetier_api_key` metadata entry,
  which is what every code path actually reads. An existing `keys_cache` value is left alone in
  the preferences file rather than deleted - nothing reads it any more, and removing it on
  upgrade would be the one destructive step in an otherwise additive change.

### v5.2 - connection setup bugfixes (Mick Mifsud)

- **Flaky first-time connection setup.** `RepetierOutputDevicePlugin` decided whether to push
  the API key into a live connection by comparing the Repetier server instance's own name
  against Cura's auto-generated machine container `id` — two unrelated values that only matched
  by coincidence. This is why setup required repeatedly deleting/re-adding the printer profile.
  Fixed by persisting an explicit `repetier_instance_id` link on the machine when "Connect" is
  clicked, and matching on that. Existing (accidentally-working) profiles are migrated
  automatically on first reconnect (legacy id-match still honored as a fallback, then
  self-heals by backfilling the new metadata).
- **API key never validating on new profiles**, leaving "Connect" permanently disabled. The
  wizard's "RepetierID" and "API Key" fields were reading Cura container metadata keyed by the
  *Repetier server instance's name* instead of the *active machine's id* — essentially never a
  valid lookup for a fresh profile. Fixed to read the printer slug directly off the selected
  instance and the API key from the active machine.
- Same root-cause bug (server-instance identity vs. machine id) was also present in the
  instance-list "linked instance" bolding (`font.italic` was comparing against a nonexistent
  `.key` property and the wrong metadata field) and in the "Edit" button's pre-fill logic for
  the manual-instance dialog. Both fixed to use the same reliable source.
- **"Get Printers" button required multiple clicks**, and appeared to "cache" against the IP.
  `getPrinterList()` fires an async network request but the QML read the result synchronously
  right after calling it — always one click behind. Added a `printersChanged` signal (properly
  notified when the response actually lands) and an `isFetchingPrinters` busy flag; the button
  now disables while in flight and the dropdown populates reliably on the first response.
  Re-fetching now also preserves the current selection if it's still present in the new list.
- **`UnboundLocalError` crash silently breaking printer status polling** whenever a `stateList`
  response omitted `numExtruder` (seen with a real printer profile) — `printer_state` was only
  assigned inside a conditional branch but used unconditionally afterward. The `except:` handler
  for this case then also crashed on `printer.activePrintJob` being `None`. Both fixed.
- A second, identical `AttributeError` landmine in the `listPrinter` response handler
  (`self._key` was never defined anywhere — should have been `self._repetier_id`).
- **"Store G-code on the printer SD card" checkbox silently did nothing** — the setting was
  read back with a case-mismatched metadata key (`Repetier_store_sd` vs. the stored
  `repetier_store_sd`), so it always evaluated to the default (off).
  Fixed to use the matching, correctly-cased key.
- Unguarded `location_url` dereference in the upload-finished handler — would crash if Repetier
  ever omits the `Location` header on a successful auto-print upload. Added a guard with a
  clear error message instead.
- Missing `QSslConfiguration`/`QSslSocket` imports and PyQt6 enum-scoping issues
  (`FollowRedirectsAttribute`, `VerifyNone`) in `DiscoverRepetierAction._createRequest()` —
  currently unreachable dead code (not wired to any UI button) but would have crashed
  immediately if ever invoked.
- Duplicate `connectionStateChanged` signal connections stacking up on every reconnect attempt,
  causing repeated/duplicated `addOutputDevice`/`removeOutputDevice` calls during setup. Now
  disconnects before reconnecting.
- `RepetierOutputDevice.connect()` had no idempotency guard, so rapid successive calls (e.g.
  from `setInstanceId()` and `setApiKey()` each triggering a reconnect) restarted the poll timer
  and re-issued a burst of duplicate HTTP requests. Now a no-op while already
  connecting/connected.
- Invalid API key (HTTP 401) left the connection silently stuck in "Connecting" with no visible
  error state. Now surfaces a proper `Error` state and recovers to `Connected` automatically on
  the next successful poll once the key is corrected.

### Changed

- Instance list now bolds (moderate weight, not full bold) the Repetier instance currently
  linked to the active printer, and shows a "currently linked" label when it's selected.
- "Connect" is disabled while viewing the already-linked instance and enables as soon as a
  different instance is selected.
- Group dropdown ("Store print job and print") now renders Repetier-Server's `#` (default/
  ungrouped bucket) as "(Default)" instead of the raw symbol, and defaults to the first
  available group instead of leaving no selection.
- `manualPrinterDialog.onAccepted` no longer writes `repetier_id` metadata onto whichever
  machine happens to be active just from adding/editing a server entry in the list — that link
  is only ever made via the explicit "Connect" action now.

### Removed

- Dead code: `NetworkReplyTimeout.py` (never instantiated) and all references to it.
- `config.jpg`, `webcam.jpg`, and `Cura 4.1 testing doc.rtf.zip` — stale screenshots/testing doc
  from the Cura 4.1 era, superseded by the current README instructions.
- README's "must match the Instance Name" workaround note — no longer applicable now that
  linking is explicit rather than name-coincidence-based.
