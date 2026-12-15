# Eternal-Gauntlet

A fork of [SteamDeckHomebrew/decky-loader](https://github.com/SteamDeckHomebrew/decky-loader) for Eternal Core (the
Windows couch-gaming app forked from Playhub). GPLv2, like upstream; every upstream credit and the LICENSE stay as they
are. The reconnect patch is by Andrea Sgarro (LoZazaMastro), see PLAYHUB-RECONNECT.md.

## Branches

| Branch | Base | Carries |
| --- | --- | --- |
| `eternal/main` | upstream `main` (4.x; `v4.0.0-pre1` = `24082fe` + `a1bb3f7`) | everything below; for the ES-module Steam client |
| `eternal/v3` | `eternal/base` (upstream `v3.3.1`) | everything below; for today's webpack Steam client |
| `eternal/base` | upstream `v3.3.1` (`ffd103b`) | the Playhub reconnect patch only (`fd244da`), as shipped in Playhub's assets |

`eternal/base` is frozen history: it documents the private `3.3.1+playhub.reconnect.1` build. It carries a
double-encoded `Valve™` context name (`Valveâ„¢`, see PLAYHUB-RECONNECT.md); `eternal/v3` fixes it. Do not merge
`eternal/v3` into `eternal/main` or the other way round: the same layers are applied to both (cherry-picked, or
re-done by intent where upstream differs).

## Which line Core bundles

Core bundles Gauntlet builds, not upstream's, and needs both lines while Steam moves to ES modules:

- Decky 3 (`eternal/v3`) finds Steam's internals through webpack (`window.webpackChunksteamui`). It cannot run on the
  ES-module client.
- Decky 4 (`eternal/main`) looks only at `script[type=module]` from `steamloopback.host`. It cannot run on the webpack
  client.

So Core picks by the Steam client, not by user choice: if the installed client's Big Picture UI is loaded as ES
modules (`<Steam>/steamui/index.html` has `<script type="module" ...>` entries; today the beta and the Steam Frame),
install the 4.x build; otherwise the 3.x build. Re-check on every Steam client update (the beta flips it) and swap
the bundled `PluginLoader*.exe` with Decky stopped. Core's compatibility rule reads the major version
(`DeckySteamPairing`): 3 for webpack, 4 for ES modules. The `index.html` marker is how the two clients differ by
upstream's code; confirm it on a real client before relying on it alone (fallback: try the matching major and
watch for Decky's QAM tab).

## Layers (both lines)

| Layer | Files | Commit subject prefix | `eternal/main` | `eternal/v3` |
| --- | --- | --- | --- | --- |
| Reconnect | `injector.py`, `main.py` (reinjector), 4.x: `instrumentation.py`; `tests/test_reinjector_recovery.py`, 4.x: `tests/test_injector_reconnect.py`, 3.x: `tests/test_shared_context_names.py`; `PLAYHUB-RECONNECT.md` | `Reconnect:` | done (port) | done (original + `Valve™` fix) |
| Windows fixes | `pyinstaller.spec`, `updater.py` (`DECKY_NOCONSOLE`), `localplatformwin.py` (user name); `tests/test_windows_noconsole.py`, `tests/test_windows_login.py` | `Windows:` | done | done |
| Core is the only updater | `eternal_policy.py`, `updater.py`, `pyinstaller.spec`; frontend `updater.ts`, settings general page, `plugin-loader.tsx`; `tests/test_eternal_core_updater.py` | `Core:` | done | done |
| Store | `eternal_policy.py`, `browser.py` (one line); frontend `eternal.ts`, `store.tsx`, `TitleView.tsx`; `tests/test_eternal_store.py` | `Store:` | done | done |
| Failure report | `eternal_failures.py`, hooks in `loader.py`, `plugin/sandboxed_plugin.py`, `plugin-loader.tsx`; `tests/test_eternal_failures.py` | `Core:` | done | done |
| Transactional installs | `eternal_install.py`, `browser.py` (`_install`, `uninstall_plugin`); `tests/test_eternal_install.py` | `Core:` | done | done |
| Quiet developer surfaces | `eternal_policy.py`; frontend settings pages; `tests/test_eternal_quiet_developer.py` | `Core:` | done | done |
| Plugin containment | `eternal_containment.py`, `eternal_policy.py`, hooks in `loader.py`, `main.py`, `plugin/plugin.py`, `plugin/sandboxed_plugin.py`; `tests/test_eternal_containment.py` | `Core:` | done (Mark V) | done (Mark V) |
| Home folder | `eternal_home.py`, `localplatformwin.py` (one hook), `main.py`, `eternal_failures.py` (mirror); `tests/test_eternal_home.py` | `Core:` | done (Mark V) | done (Mark V) |
| Windows CI | `.github/workflows/eternal-build-windows.yml` | `CI:` | done | done |
| Branding | PE version resource, product name | `Branding:` | not yet | not yet (`playhub-version.txt` from `eternal/base` still pins 3.3.1) |
| Fork notes | `ETERNAL.md`, `CHANGELOG-ETERNAL.md` | `Docs:` | this file | this file |

## Policy switches

Read by `backend/decky_loader/eternal_policy.py`, in this order: the environment variable, then the setting in
`<homebrew>/settings/loader.json`, then the default. Every default is upstream behaviour. The frontend reads them
through the WebSocket route `eternal/get_policy` (`frontend/src/eternal.ts`).

| Switch | Environment | Setting | Default | Effect |
| --- | --- | --- | --- | --- |
| Core is the only updater | `DECKY_CORE_MANAGED` | `eternal.coreManagesUpdates` | off (on in builds from `eternal-build-windows.yml`) | no update check or notice; `updater/do_update` and `updater/download_testing_version` raise `CoreManagedError`; `get_testing_versions` answers `[]`; the Updates section and the update-channel select are hidden |
| Store catalogue | `DECKY_STORE_URL` | `eternal.storeUrl` | none (upstream's store select, `https://plugins.deckbrew.xyz/plugins`) | the store, plugin update checks and the install counter use this URL; the store select is hidden |
| Hide the store | `DECKY_HIDE_STORE` | `eternal.hideStore` | off | hides the QAM store button and the store select |
| Quiet developer surfaces | `DECKY_QUIET_DEVELOPER` | `eternal.quietDeveloper` | off | hides the developer-mode toggle, the Developer and Testing pages, the update-channel and store selects, and developer actions in the plugin list (hiding only) |
| Plugin containment | `DECKY_CONTAINMENT` (`off`, `record`, `on`) | `eternal.containment` (same strings) | `record` | `record`: the start ledger and the containment report are written, every plugin loads as upstream; `on`: failing plugins are skipped, safe start and stand-down act; `off`: nothing is written |
| Essential plugins | `DECKY_ESSENTIAL_PLUGINS` (names or folders, `;`-separated) | `eternal.essentialPlugins` (list) | `gaming-mode` (Core's plugin) | never skipped or ended for failing; only a stand-down holds them back. Added to the default, never replacing it |
| Home folder | `DECKY_HOME` (absolute path) | none (the setting would live in the folder it names) | none: upstream's `homebrew` | Gauntlet's root moves to this folder after a one-time copy (below). Windows only |

Flags accept `1/0`, `true/false`, `yes/no`, `on/off`; settings must be JSON booleans (containment and the essential
list take the strings shown).
`get_policy` also answers `containment`. The store URL must be http(s)
with no query or fragment. `pyinstaller.spec` bakes `DECKY_CORE_MANAGED` from the build environment with
`os.environ.setdefault`, so a value Core sets when it starts Decky still wins.

## Failure report (`gauntlet-failures.json`)

`<homebrew>/settings/gauntlet-failures.json` (on Windows `%USERPROFILE%\homebrew\settings\`, or
`PRIVILEGED_PATH\settings\`; under `DECKY_HOME\settings\` once the home folder has moved, mirrored back into
`homebrew\settings\` for one release) holds the plugin failures that are still current, for Core Health. Written by
`eternal_failures.py`; also readable over WebSocket as `eternal/get_failures`. Absent file = no failures recorded.

```json
{
  "format": 1,
  "updated": "2026-12-03T17:52:24Z",
  "failures": [
    {
      "plugin": "Awesome Mix",
      "folder": "Awesome Mix",
      "stage": "start",
      "error": "Traceback (most recent call last): ...",
      "time": "2026-12-03T17:52:24Z",
      "count": 2,
      "loader": "v3.3.1"
    }
  ]
}
```

- `plugin`: the plugin name from `plugin.json`, or the folder name when the name is unknown (`scan`, and a `load`
  that failed before `plugin.json` was read). `folder`: the folder under `plugins/`, or `null` (install failures
  before extraction).
- `stage`: `scan` (a folder in `plugins/` without `plugin.json`: never loaded, often a leftover of a failed install),
  `load` (the loader could not read or start the plugin), `start` (the plugin's backend process failed to import or
  start `main.py`), `frontend` (the plugin's JS bundle failed to import), `install`, `uninstall`.
- `error`: one line (`Type: message`) or a traceback, at most 4,000 characters (the end is kept). `time`: UTC,
  ISO 8601, last failure. `count`: failures of this plugin at this stage since the entry was created. `loader`:
  the Decky version that wrote it.
- A repeat failure replaces its entry (count + 1); a later success of the same plugin and stage removes it; an
  uninstall removes all of the plugin's entries; a `scan` entry goes when the folder goes. At most 50 entries, oldest
  dropped. Newest last.
- Written with an atomic replace (a uniquely named temporary file + rename, retried while a reader holds the file on
  Windows). The loader and each plugin's backend process (stage `start`) write it. Every read-modify-write holds an
  OS lock on `gauntlet-failures.json.lock` next to it (`msvcrt.locking` on Windows, `fcntl.flock` elsewhere), with a
  thread lock inside it, so simultaneous writers lose no entries. A writer waits up to 2 seconds for the lock; past
  that it writes anyway (and logs it once), so a stuck lock never drops a report. The lock file stays; never delete
  it. Readers (Core) take no lock: read the report with sharing (do not lock it), and treat an unreadable file as
  "no data" and retry later.

## Home folder (`DECKY_HOME`, Windows)

`eternal_home.py`. Upstream keeps everything in `%USERPROFILE%\homebrew` (or `UNPRIVILEGED_PATH`, then
`PRIVILEGED_PATH`). When `DECKY_HOME` names another absolute folder (Core: `%LOCALAPPDATA%\Eternal\Gauntlet`), the
loader moves its root there with a one-time **copy**:

1. At the loader's start, before any path is read, every top-level folder of the old tree except `services` (Core's:
   the loader executables, `core-decky.json`), `logs` (old logs stay) and `plugins.gauntlet-staging` is copied into
   `<home>\.gauntlet-migration-<id>\` (links stay links).
2. Every file is checked against its source by SHA-256 (links by their target).
3. Each folder is renamed into `<home>`. A folder already there is set aside as `<name>.before-migration-<UTC time>`,
   never deleted or merged.
4. `<home>\settings\gauntlet-home.json` is written last (`{"home": 2, "migratedFrom", "migratedAt", "copied",
   "setAside", "files", "bytes"}`). It is the commit point: without it the old tree stays in use.

Nothing in the old tree is changed or deleted. A failed copy or check is logged, shown in the containment report
(`home.error`), leaves the old tree in use and is tried again at the next start; only Gauntlet's own staging copy is
removed. Plugin backends never migrate: they read the marker, so they always agree with the loader, and they get the new
root as `DECKY_HOME` and their folders as `DECKY_PLUGIN_SETTINGS_DIR`, `DECKY_PLUGIN_RUNTIME_DIR`, `DECKY_PLUGIN_LOG_DIR`
and `DECKY_PLUGIN_DIR`, as upstream. A plugin that hard-codes `~\homebrew` still finds the old copy (stale).

The old tree stays readable as a fallback for this release: `gauntlet-failures.json` and `gauntlet-containment.json` are
mirrored into `homebrew\settings\` after every write (`MIRROR_LEGACY_REPORTS`; remove it in the release after the one
Core pins with `DECKY_HOME`). Without `DECKY_HOME`, or when it names the old tree, nothing changes. The variable is
read on Windows only (`localplatformwin.get_unprivileged_path`); upstream Decky does not read it (it only sets it for
plugins), so an upstream loader started with it keeps `homebrew`.

## Plugin containment (`gauntlet-starts.json`, `gauntlet-containment.json`)

`eternal_containment.py`. Not a sandbox: it limits what a **broken** plugin does to later starts. Mode
`DECKY_CONTAINMENT` (`record` by default: it records and names, and changes nothing).

**A plugin backend's start.** `PluginWrapper.start` passes the backend a `multiprocessing.Event`; the backend sets it
once `main.py` imported, `_migration` ran, `Plugin` was created, `_main` was scheduled and its socket is open (a `_main`
that blocks the loop before its first `await` never sets it). The loader watches each start: **started**, **crashed**
(the process ended first; when it ended with a non-zero code without recording, the loader records stage `start`
itself: *The backend process ended while starting (exit code N)*), **hung** (not started within 90 s: stage `start`,
*The backend did not finish starting within 90 s*), **slow** (started after that; the plugin was left alone), or
**stopped** (the loader stopped it on purpose: no failure). With `on`, a hung backend is ended (`Process.kill`, on
Windows `TerminateProcess`) and a crashed or hung plugin is started once more after 2 s; essential plugins are never
ended for being slow.

**Skipped and named.** A plugin whose last two start attempts with the same files (`plugin.json`, `package.json`,
`main.py`) crashed or hung, in one start or across starts, is skipped at the next start: not started, listed by Decky
as disabled (so the frontend, the plugin list and every route work unchanged), and named in the report. It stays
skipped until its files change (a newer version), it is enabled again in Decky's plugin list, or Core calls
`eternal/retry_plugin`. Essential plugins (Core's `gaming-mode` and `DECKY_ESSENTIAL_PLUGINS`) are never skipped
for failing.

**Boot-loop guard.** Every loader start is a "boot" in the ledger, unclean until it **settles**: every backend has an
outcome and the loader stayed up 60 s more, or it shut down on purpose (on Windows Decky is ended with
`TerminateProcess`, so no exit hook is relied on). Two unclean boots in a row within 10 minutes: **safe start**, only
essential plugins load. The plugin that was the culprit of both (the first to crash or hang in it, else the last one
still starting when it ended) is skipped as above (`boot-loop`). A third unclean boot after a safe start: **stand
down**, no plugin loads at all; Big Picture and Decky's own UI still come up. A settled start ends the run.
`eternal/containment_reset` (Core's *Load them again*) forgets every strike and unclean boot and loads what this start
skipped.

`<root>\settings\gauntlet-starts.json` (the ledger, loader-only, 20 boots):

```json
{
  "format": 1,
  "resetAt": null,
  "releases": { "Forge": 1797000000.0 },
  "boots": [
    {
      "id": "3f2a9c1b7d04", "epoch": 1797000100.0, "startedAt": "2026-12-14T21:00:00Z", "loader": "v3.3.1",
      "containment": "on", "enforced": true, "mode": "normal", "decided": { "mode": "normal", "reason": null,
      "uncleanStarts": 0, "culprit": null }, "settled": true, "settledAt": "2026-12-14T21:01:12Z", "ended": null,
      "order": ["Awesome Mix", "Forge"],
      "plugins": {
        "Forge": { "folder": "eternal-forge", "version": "1.4.0", "fingerprint": "9c0e1b2a3d4f5e6a",
                   "attempts": [ { "outcome": "crashed", "epoch": 1797000102.0, "error": "ImportError: ..." } ],
                   "skipped": null }
      }
    }
  ]
}
```

**For Core:** `<root>\settings\gauntlet-containment.json` (rewritten on every change; also `eternal/get_containment`;
mirrored into `homebrew\settings\` while the home folder has moved). Read it with sharing, like the failure report;
missing = containment off or an older Gauntlet.

```json
{
  "format": 1,
  "updated": "2026-12-14T21:00:03Z",
  "loader": "v3.3.1",
  "containment": "on",
  "start": { "id": "3f2a9c1b7d04", "startedAt": "2026-12-14T21:00:00Z", "mode": "safe", "wouldBe": "safe",
             "reason": "two-unclean-starts", "uncleanStarts": 2, "culprit": "Forge", "settled": false },
  "skipped": [
    { "plugin": "Forge", "folder": "eternal-forge", "version": "1.4.0", "reason": "boot-loop", "strikes": 0,
      "since": "2026-12-14T21:00:00Z", "error": null, "enforced": true },
    { "plugin": "Awesome Mix", "folder": "eternal-mix", "version": "1.3.0", "reason": "safe-start",
      "since": "2026-12-14T21:00:00Z", "enforced": true }
  ],
  "willSkip": [
    { "plugin": "Assemble", "folder": "eternal-assemble", "reason": "crashed-at-start", "strikes": 2,
      "error": "Traceback ...\nModuleNotFoundError: No module named 'pypresence'", "enforced": true }
  ],
  "home": { "legacy": "C:\\Users\\vonn\\homebrew", "home": "C:\\Users\\vonn\\AppData\\Local\\Eternal\\Gauntlet",
            "migrated": true, "error": null, "migratedAt": "2026-12-14T20:59:58Z" }
}
```

- `start.mode`: what this start did, `normal`, `safe` or `stand-down` (always `normal` in `record`); `wouldBe`: what
  `on` would have done. `reason`: `two-unclean-starts`, `unclean-after-safe-start` or `null`.
- `skipped[].reason`: `crashed-at-start`, `hung-at-start`, `boot-loop` (these last until released or a new version),
  `safe-start`, `stand-down` (this start only). `enforced: false` = record mode, the plugin loaded anyway. `error`: the
  last start error (at most 500 characters, the end kept). `since`: the start that first skipped it.
- `willSkip`: plugins that failed their second start in a row during this start (they are down now and skipped next
  time).
- `home`: the home folder's state this start (`null` without `DECKY_HOME`).
- Routes: `eternal/get_containment` (the report), `eternal/retry_plugin(name)` (release and load now; `false` if not
  installed), `eternal/containment_reset()` (Load them again; answers the names it loaded).

**Limits.** No Job Objects, memory caps or priority (the design's per-plugin Job is not built), no hang watchdog after a
backend has started, no permissions, no signatures or rollback (GAUNTLET-CONTAINMENT.md sections 2 and 4). Frontend
failures are reported (stage `frontend`) but are not strikes. A boot ended by Core within 60 s of its plugins starting
(an update, a restart) counts as unclean, which is why `record` is the default until the TV has shown clean ledgers.

## Transactional installs

`eternal_install.py`. A plugin ZIP is hash-checked, extracted into `<homebrew>/plugins.gauntlet-staging/<id>/new/`
(next to `plugins/`, never inside it), and validated: exactly one top folder (not a name Windows refuses: no
trailing dot or space, no device name such as `CON`, `NUL`, `COM1` or `LPT1`, with or without an extension), no
absolute or `..` paths, at most 4 GiB unpacked, a parseable `plugin.json` with `name`, `author` and `flags` whose
name matches the request (dev installs take the name from it). Remote binaries are downloaded into the staged
folder. Only then is the running version stopped and moved to `<id>/old/`, and the new folder renamed into
`plugins/`; if that fails the old version is moved back and restarted. Uninstall moves the folder out of `plugins/`
in one rename before deleting it, so a file in use on Windows leaves it whole. At startup `recover()` restores any
version an interrupted swap left in staging, then deletes staging (never the only copy of a plugin). Every rename in
a transaction (swap, rollback, uninstall, recovery) is retried for up to half a second (10 tries, 50 ms apart) on
`PermissionError`, which is how a Windows sharing violation from a scanner or indexer shows up; any other error
fails at once.

Differences from upstream: an update stops the old version (`stop()`) instead of uninstalling it, so its
`_uninstall` hook does not run and its hidden/frozen/disabled/order settings are kept; `loader/plugin_download_finish`
is always sent; an unreachable install counter does not fail the install.

## Building on Windows (CI)

`.github/workflows/eternal-build-windows.yml` runs on every push to `eternal/v3` and `eternal/main`, and on demand:

```text
gh workflow run eternal-build-windows.yml --ref eternal/v3 -R M2ljay/Eternal-Gauntlet
gh workflow run eternal-build-windows.yml --ref eternal/main -R M2ljay/Eternal-Gauntlet
```

GitHub dispatches only workflows whose file is on the repository's default branch; the fork's default branch is
`main` (the upstream mirror), so on-demand runs need the default branch set to `eternal/main` first.

It builds `PluginLoader-win.exe` and `PluginLoader-win-noconsole.exe` (artifacts of the same names, each with a
`.sha256`), version `<latest upstream tag>+eternal.<run number>` unless the `version` input is set (Decky shows
`v3.3.1` / `v4.0.0-pre1`: the local part is dropped, the major is kept), with `DECKY_CORE_MANAGED=1` baked unless
`core_managed` is false. It checks the PE subsystem (console 3, no-console 2) and the baked switches, then runs the
fork tests on Windows. Upstream's workflows are unchanged and still run on push.

## Merging upstream (the layering rule)

1. Every Eternal change is its own commit, with one of the prefixes above, touching as few upstream files as
   possible. New behaviour goes in new files when it can (a new module, a new test file), and an upstream file gets
   the smallest hook that calls into it.
2. Never rebase published history. Merge an upstream tag or `main` into `eternal/main`
   (`git fetch origin && git merge --no-ff origin/main`), and an upstream 3.x tag, if one comes, into `eternal/v3`.
3. On a conflict, re-apply the layer's **intent** (written down here and in PLAYHUB-RECONNECT.md), not its old text.
   The 3.3.1 to 4.x port of the reconnect patch is the worked example.
4. After every merge run all fork tests on the branch (they need Python 3.10+, aiohttp and watchdog;
   `tests/eternal_stubs.py` stubs `setproctitle` if it is missing):

   ```text
   PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p "test_*.py"
   ```

   `test_packaged_reconnect.py` exists only on `eternal/base` and `eternal/v3` (frozen-build checks); without
   PyInstaller and a build tree under `DECKY_TEST_BUILD_ROOT` it is skipped.
5. Keep the version scheme upstream's. A fork build is `<upstream version>+eternal.<n>` (for example
   `4.0.0+eternal.1`); Core's compatibility rule reads the major version (`DeckySteamPairing`), so the suffix must
   never change it.

## Windows support (both lines)

- **Console flag (fixed):** `pyinstaller.spec` and `updater.py` used `bool(os.getenv("DECKY_NOCONSOLE", "0"))`, and
  `bool("0")` is `True`: the "console" build came out windowless and the updater asked for the `-noconsole` asset.
- **`os.getlogin()` (fixed):** it fails without a console session (a scheduled task, a service, a windowless parent).
  `get_username`, `get_effective_username` and `get_unprivileged_user` fall back to `getpass.getuser()`, then
  `%USERNAME%`.
- **Deleting plugins (fixed):** read-only files no longer stop a delete; uninstall no longer half-deletes a folder
  with a file in use; `file:///C:/...` artifacts work, percent-encoded too (`Awesome%20Mix.zip`).
- **No self-update on Windows:** `Updater.isSupported = ON_LINUX` upstream. Core installs and updates Decky
  (`DeckyInstallerService`), and Gauntlet builds say so (`DECKY_CORE_MANAGED`).
- **Stubbed platform layer:** `localplatformwin.py` stubs `restart_webhelper`, services, chown/chmod.
  `service_restart("plugin_loader")` exits with code 42 and relies on the caller to restart the process (Core's agent
  does).
- **Release job names are swapped** in upstream's `release.yml` (`build_win_x86_64` runs the arm64 workflow and the
  other way round). Both run, so the artifacts are right; Gauntlet builds use `eternal-build-windows.yml` instead.
- **Unverified here:** whether upstream's `v4.0.0-pre1` release carries Windows assets. Gauntlet builds its own.

## Decky 4 for plugins: what changed (read from upstream's code)

Sources: `frontend/src/index.ts`, `hooks/router.tsx`, `hooks/tabs.tsx`, `hooks/toaster.tsx`, `plugin-loader.tsx`,
`backend/decky_loader/injector.py`, `instrumentation.py`, and `@decky/ui` 5.0.2's `dist/module-system.js`,
`class-mapper.js`, `utils/static-classes.js`.

### Module lookup

- Decky 3 (`@decky/ui` 4) reads webpack: `window.webpackChunksteamui`, `findModule`/`findModuleExport` over webpack
  module exports, minified export names (`b3`, `rV`) stable per Steam build.
- Decky 4 (`@decky/ui` 5) has **no webpack path at all**. At boot it `import()`s every
  `script[type=module]` from `steamloopback.host` and its `__vite__mapDeps` dependencies, and keeps:
  - `modules`: `Map<file, namespace>` (ES module exports, plus `file#cjs_<name>` for bundled CommonJS);
  - `moduleScopes`: `Map<file, scope>`, each module's **top-level variables**, read from V8's `[[Scopes]]` of an
    exported function. The backend does this over CDP (`Tab.get_module_scope`, route
    `instrumentation/resolve_scope`), because most Steam internals are no longer exported.
- By this code, Decky 4 cannot run on webpack Steam (it looks only at module scripts, so React is not found), and
  Decky 3 cannot run on the ES-module client (no webpack chunk array). That matches what was seen on real clients
  (Core's `docs/eternal/DECKY-4.md`).

### Finder API (`@decky/ui` 5, `module-system.d.ts`)

| Function | Searches | Note |
| --- | --- | --- |
| `findModule(filter)` | each module namespace and its `default` | same shape as 4.x |
| `findModuleExport(filter, minExports?)` / `findModuleByExport` / `findModuleDetailsByExport` | exports | filter gets `(export, name)` |
| `findVar(filter, minVars?)` / `findModuleScopeByVar` / `findScopeDetailsByVar` | module-scope variables | **new**; most stores, components and class maps live here |
| `findScope(filter)` | whole module scopes | **new** |
| `createModuleMapping` / `createScopeMapping` / `createVarMapping` | build maps | **new** |
| `findModuleChild(find)` | modules | **deprecated**: logs a warning with a stack on every call, "will be removed soon" |
| `findAllModules(filter)` | modules | **deprecated**, same warning |

Exports and variable names on the ES-module client are minified per build: match by behaviour (methods, source
text), never by name.

### Class names

- Steam's class strings are hashed on the ES-module client. `@decky/ui` 5's `classMap`/`classModuleMap` are built
  with `createVarMapping` over module scopes: an object whose every value is a string is a class map, keyed by the
  original class name (`{ Clock: "_c5Hh" }`).
- `@decky/ui` 5's named class exports (`quickAccessMenuClasses`, `gamepadDialogClasses` ...) come from generated
  per-build data (`utils/classData/<CLSTAMP>.ts`, picked by `window.CLSTAMP`), and only a few
  (`appDetailsHeaderClasses`, `gamepadUIClasses`, `gamepadTabbedPageClasses`, `gamepadContextMenuClasses`) are
  looked up live. On a Steam build the data does not know, those exports are empty. Use `findClassModule` /
  `classMap` instead.

### React

- `window.SP_REACT`, `SP_REACTDOM`, `SP_JSX` are still set (found through the module system), and plugins still get
  `react`, `react-dom` and `@decky/ui` as the globals `SP_REACT`, `SP_REACTDOM` and `DFL`.

### Routing and patches

- `routerHook.addRoute`, `addPatch`, `removePatch`, `addGlobalComponent` keep their signatures.
- The router is now patched per UI mode (`SteamClient.UI.RegisterForUIModeChanged`): only Gamepad UI
  (`EUIMode.GamePad`); desktop is not implemented. It waits for the lock screen
  (`securitystore.IsLockScreenActive`) before patching.
- The `Route` component is found with `findVar` (source contains `routePath:` and `.match?.path`), not through the
  `router-backstack` module.
- Route children are wrapped in `<ErrorBoundary>`; patched route types are wrapped in a new function component.

### Quick Access tabs

- Registration through the plugin definition (`definePlugin` → `content`, `icon`, `title`) is unchanged.
- The QAM renderers (`QuickAccessMenuBrowserView`, and `QuickAccessMenuEmbedded` when present) are found with
  `findModuleScopeByVar` instead of `findModuleByExport`; the tab objects still carry `decky: true`,
  `initialVisibility` and `qAMVisibilitySetter`.
- **New:** a VR dashboard bar hook (Steam Frame): Decky adds its own button (id 999) with a popup holding the plugin
  list. Plugins do not register there themselves yet.

### Toasts

- The toaster finds Valve's toast renderer with `findVar` (source contains ``controller:`notification`,method:``) and
  replaces it through `injectFCTrampoline`. The `toaster.toast(...)` API for plugins is unchanged.

### Callables and the backend

- Unchanged: `@decky/api` `callable()` / `call()`, `addEventListener`, the WebSocket router and its message types,
  the Python plugin API. 4.x connects to the backend **before** waiting for Steam's init (it needs the backend for
  scope resolution), so a plugin's backend may be called earlier in Steam's startup than on 3.x.

### Injector (backend)

- One reader task per debugger tab fans messages out to subscriber queues; commands and the event loop can listen at
  the same time (see PLAYHUB-RECONNECT.md for the port and two fixes on top).
