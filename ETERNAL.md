# Eternal-Gauntlet

A fork of [SteamDeckHomebrew/decky-loader](https://github.com/SteamDeckHomebrew/decky-loader) for Eternal Core (the
Windows couch-gaming app forked from Playhub). It follows upstream's 4.x line, so Core keeps working on the Steam
client that loads its UI as ES modules. GPLv2, like upstream; every upstream credit and the LICENSE stay as they are.

## Branches

| Branch | Base | Carries |
| --- | --- | --- |
| `eternal/main` | upstream `main` (4.x; `v4.0.0-pre1` = `24082fe` + `a1bb3f7`) | everything below |
| `eternal/base` | upstream `v3.3.1` (`ffd103b`) | the Playhub reconnect patch only (`fd244da`), as shipped in Playhub's assets |

`eternal/base` is frozen history: it documents the private `3.3.1+playhub.reconnect.1` build. It carries a
double-encoded `Valve™` context name (`Valveâ„¢`, see PLAYHUB-RECONNECT.md); do not merge it into `eternal/main`.

## What `eternal/main` carries

| Layer | Files | Commit subject prefix | Status |
| --- | --- | --- | --- |
| Reconnect | `backend/decky_loader/injector.py`, `main.py` (reinjector), `instrumentation.py` (`release_tab`); `tests/test_reinjector_recovery.py`, `tests/test_injector_reconnect.py`; `PLAYHUB-RECONNECT.md` | `Reconnect:` | done |
| Windows fixes | `backend/pyinstaller.spec`, `backend/decky_loader/updater.py` (`DECKY_NOCONSOLE`); `tests/test_windows_noconsole.py` | `Windows:` | started |
| Branding | PE version resource, product name | `Branding:` | not yet (see below) |
| Store | Core's plugin store / catalogue integration | `Store:` | not yet |
| Core abilities | loader-side hooks Core's plugin needs | `Core:` | not yet |
| Fork notes | `ETERNAL.md` | `Docs:` | this file |

## Merging upstream (the layering rule)

1. Every Eternal change is its own commit, with one of the prefixes above, touching as few upstream files as
   possible. New behaviour goes in new files when it can (a new module, a new test file), and an upstream file gets
   the smallest hook that calls into it.
2. Never rebase published history. Merge an upstream tag or `main` into `eternal/main`:
   `git fetch origin && git merge --no-ff origin/main` (or a tag such as `v4.0.0`).
3. On a conflict, re-apply the layer's **intent** (written down in its doc: PLAYHUB-RECONNECT.md for reconnect), not
   its old text. The 3.3.1 to 4.x port of the reconnect patch is the worked example: upstream rewrote the message
   reader, so the patch was re-done on the new design.
4. After every merge run all fork tests (they need only Python 3.10+ and aiohttp):

   ```text
   PYTHONPATH=backend python3 -X utf8 -m unittest discover -s tests -p "test_*.py"
   ```

   `test_packaged_reconnect.py` exists only on `eternal/base` (frozen-build checks); it is not part of this run.
5. Keep the version scheme upstream's. A fork build is `<upstream version>+eternal.<n>` (for example
   `4.0.0+eternal.1`); Core's compatibility rule reads the major version (`DeckySteamPairing`), so the suffix must
   never change it.

## Windows support in upstream 4.x

Upstream still builds Windows: `.github/workflows/build-win-x86_64.yml` and `build-win-arm64.yml` call `build.yml`
(Python 3.14.8, Node 26, PyInstaller) twice, with `noconsole` false and true, and `release.yml` publishes
`PluginLoader-win.exe`, `PluginLoader-win-noconsole.exe` and the arm64 pair. Gaps found by reading the code:

- **Console flag (fixed here):** `pyinstaller.spec` and `updater.py` used `bool(os.getenv("DECKY_NOCONSOLE", "0"))`,
  and `bool("0")` is `True`. So the "console" build is windowless too, and the updater looks for the `-noconsole`
  asset from either build.
- **No self-update on Windows:** `Updater.isSupported = ON_LINUX`. Core installs and updates Decky itself
  (`DeckyInstallerService`), so this is fine for Core, but it means the loader's own updater UI is inert there.
- **Stubbed platform layer:** `localplatformwin.py` stubs `restart_webhelper`, services, chown/chmod.
  `inject_javascript`'s "already loaded, restart the webhelper" branch is Linux-only, so on Windows a stale injection
  is simply re-injected. `service_restart("plugin_loader")` exits with code 42 and relies on the caller to restart the
  process (Core's agent does).
- **`os.getlogin()`** (`get_username`, `get_unprivileged_user`) fails without a console session (for example when run
  as a scheduled task or service). Core starts Decky in the user session, so this has not bitten; it is a known trap.
- **Release job names are swapped** in `release.yml` (`build_win_x86_64` runs the arm64 workflow and the other way
  round). Both run, so the artifacts are right; only the names mislead.
- **Unverified here:** whether the `v4.0.0-pre1` GitHub release actually carries Windows assets (no GitHub API access
  from the session that wrote this). Check the release page before Core bundles a 4.x build.
- **Branding/provenance:** `eternal/base`'s `playhub-version.txt` (PE version resource) pins `3.3.1` and is not
  carried. A 4.x equivalent should be generated from the dynamic version at build time, not hard-coded. Not done.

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
