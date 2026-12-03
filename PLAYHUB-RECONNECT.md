# Reconnect patch (Playhub, by LoZazaMastro), on Decky 4.x

Origin: Andrea Sgarro (LoZazaMastro) wrote this patch for Decky Loader v3.3.1 (private build
`3.3.1+playhub.reconnect.1`, shipped unused in Playhub's assets). Eternal-Gauntlet carries it on two branches:

- `eternal/base`: v3.3.1 + the original patch (commit `fd244da`).
- `eternal/main`: upstream `main` (4.x line, `v4.0.0-pre1` and later) + this patch re-applied by intent. The 4.x
  injector changed underneath it, so the code is not a cherry-pick. See below.

The original GPLv2 license and all contributors are preserved. The patch touches only the local debugger
connection lifecycle: no Steam files are changed and Steam is never restarted by it.

## What it guarantees

1. **Discovery, handshake and `Page.enable` are one lifecycle boundary.** Steam may replace a debugger target between
   `/json`, the WebSocket handshake and `Page.enable`. Any failure there closes that exact tab and retries.
2. **`Page.enable` must be acknowledged** (a CDP reply with `result` and no `error`) within 3 seconds. A closed,
   cancelled, rejected or unresponsive target is discarded and retried.
3. **The current-context reference is published only after that acknowledgement** (`js_ctx_tab`, and on 4.x also
   `Instrumentation.tab`), and on cleanup only the reinjector's own tab is cleared (`Instrumentation.release_tab`).
4. **Startup races do not count as webhelper crashes.** `handle_crash` (the 3-strike fallback budget) runs only for
   a tab that passed `Page.enable`.
5. **Bounded backoff**: 0.25 s doubling to 2 s, reset after a successful connection. `/json` polling backs off from
   0.1 s to 2 s.
6. **Cancellation** stops the worker and closes its own connection; a failed close cannot kill the worker.
7. **`/json`** is read inside its HTTP session, with redirects refused.
8. **Startup events are not dropped**: CDP events received while nothing else is listening are kept in a bounded
   backlog (256) for the next listener. More than that drops the connection, which the reinjector retries.

## How 4.x differs, and what the port changes

Upstream 4.x (#1019) replaced the single-consumer `listen_for_message` with one reader task per tab
(`message_reader`) that fans each message out to every subscriber's queue. That lets a command wait for its reply
while the reinjector's event loop is also listening (needed by `Instrumentation`'s `resolve_scope` route). The port:

- `_send_devtools_cmd(..., receive=True)` subscribes **before** sending. Upstream sends first, so a reply the shared
  reader delivers before the command subscribes would be missed, and the call would hang.
- Each delivery is tagged with whether it went to a single subscriber. Events that only a command saw (before its
  acknowledgement, or queued behind it) go to the backlog instead of being discarded with the command's queue.
- The reader keeps events in the backlog while nobody subscribes (between `Page.enable` and the event loop, while
  `inject_javascript` runs). Upstream drops them, which could lose a `Page.domContentEventFired`.
- `listen_for_message(include_pending=True)` yields the backlog first.

Not carried from `eternal/base`: its `SHARED_CTX_NAMES` line, which had the `Valve™` title double-encoded
(`Valveâ„¢`) and so could never match. Upstream's correct text is kept, and a test pins it.

## Tests

```text
PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_reinjector_recovery.py
PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p test_injector_reconnect.py
```

- `test_reinjector_recovery.py`: the original seven fault fixtures, run on the real `loader_reinjector` source (the
  fixture owner gains a fake `Instrumentation`, which 4.x needs). No network.
- `test_injector_reconnect.py` (needs aiohttp): the real 4.x `Tab` over loopback HTTP/WebSocket. Page.enable close,
  CDP error, events before and after the ack, cancel, 3-second timeout, flood bound; the reinjector against a stale
  target (404 handshake) and against a close before the ack; a fast reply while another listener is active; the
  shared-context names. Upstream 4.x without the patch fails 13 of the 17 tests in the two files.

`tests/test_packaged_reconnect.py` (on `eternal/base`) checks the frozen PyInstaller executables. It is not carried
yet: it pins `python314.dll` and the 3.x internals. Port it when Eternal-Gauntlet builds its own Windows binaries.

None of this has run against live Steam.
