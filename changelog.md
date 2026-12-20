# Changelog

### v5.4 - Repetier-Server 2.x API keys and multi-printer setup

Tested with Repetier-Server Pro 2.0.3 and Cura 5.14.1.

- **A second printer on the same server would not accept a valid API key.** Repetier-Server 2.x
  sets an anonymous `session` cookie on every reply, even a plain `printer/info`. Qt's default
  cookie jar sent it back on later requests, and the server then judged them by that
  not-logged-in session instead of the API key, answering HTTP 203 ("requires a user session
  with adequate permissions"). The first printer could be set up because there was no cookie
  yet; any later printer, or "Get Printers", picked one up. Both the Connect Repetier dialog and
  `RepetierOutputDevice` now use a cookie jar that never stores or sends cookies
  (`NoCookieJar` / `disableCookies()`), so the server only sees the API key.
- **Rejected keys were not recognised.** Repetier-Server 2.x rejects a key with HTTP 203, or with
  HTTP 200 and `{"permissionDenied": true}`, not with 401.
  - The dialog treated a 200 as "key accepted" even when permission was denied, and showed a
    generic failure for 203. Both now read "The API key is not valid".
  - In monitoring, a denied key showed the printer as "Connected" with no data. The printer is
    now offline with "Repetier on … does not allow access to print".
  - Uploads with a denied key now report "You are not allowed to upload files to Repetier with
    the configured API key" instead of appearing to succeed. A new
    `RepetierOutputDevice._isAccessDenied()` uses `peek()`, so the reply body stays readable for
    the normal handlers.
- **One failing printer blocked the API key check for every other printer.** The dialog's
  `_instance_in_error` flag was set on an error and never cleared, so after one printer failed,
  every later check showed "Repetier is not available". `testApiKey()` now clears it, and a
  wrong key (401/203) no longer sets it.
- **Late replies overwrote the current result.** All printers share one dialog and network
  manager, and `getPrinterConfig` replies were not matched to the check in progress. A slow
  answer from a previously tested (often offline) printer could replace the result for the
  printer being configured. The dialog now remembers the URL of the current check and ignores
  any other reply. It forgets the old URL before aborting a check, so the cancelled reply is not
  reported as a connection error.
- **A key check against an unreachable server hung for about 30 seconds**, then either popped up
  a modal "Connection Timeout" box or failed silently. Meanwhile the dialog showed the
  misleading "Repetier printer name hasn't been selected…" message. A common cause is "Use HTTPS"
  being ticked for a server that only speaks HTTP on port 3344. Now:
  - the check times out after 10 seconds (`setTransferTimeout`), with no popup;
  - while it runs, the dialog shows "Checking the API key with Repetier…";
  - if it fails, the dialog says "Repetier is not available" and suggests checking the address,
    the port and that "Use HTTPS" matches the server.
- **The Edit dialog's Printer drop-down showed the previously edited instance's printer.** The
  dialog wrote the printer slug into `editText`, which a non-editable ComboBox ignores, and Save
  read the same ignored value, so the wrong printer could be stored. Opening Edit now selects the
  edited instance's own printer (`selectPrinter()`), adding it to the list if "Get Printers" has
  not been clicked yet. Add starts with nothing selected. Save stores the drop-down's actual
  selection. The old `currentIndex` binding that fought the selection was removed.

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
