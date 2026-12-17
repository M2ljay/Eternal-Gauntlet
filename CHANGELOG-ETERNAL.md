# Eternal-Gauntlet changelog

Fork changes only; upstream's history is in git. Both lines carry the same layers unless noted.
See ETERNAL.md for details.

## 4.0.0+eternal.7 (Decky Loader 4.0.0)

- Merges upstream's `v4.0.0` release (`374ac9b`: the tabs patching API, lint, the `@decky/ui` bump) into `eternal/main`.
  Every Eternal layer is unchanged; the fork tests pass. Core pins this for the ES-module Steam client, which Steam's
  stable channel now ships.

## 4.0.0-pre1+eternal.6 (Mark V milestone 2; `eternal/main` only so far)

The 3.x line (`eternal/v3`, next `3.3.1+eternal.5`) does not carry these two layers yet.

- Plugin containment (`DECKY_CONTAINMENT`, default `record`): every start of a plugin backend is watched (started,
  crashed, hung after 90 s). With `on`, a plugin whose last two starts crashed or hung is skipped at the next start,
  listed as disabled and named in `settings/gauntlet-containment.json`, until a new version is installed, it is enabled
  again, or Core asks to try it again; a crashed or hung start is tried once more; a hung backend is ended.
- Boot-loop guard: a start ledger (`settings/gauntlet-starts.json`). Two unclean starts in a row within 10 minutes
  give a safe start (only Core's plugin and the essential plugins load) and skip the plugin that was the culprit of
  both; a third unclean start stands down (no plugins; Big Picture still comes up). In `record`, it only says what it
  would do.
- Report for Core: `settings/gauntlet-containment.json` and the routes `eternal/get_containment`,
  `eternal/retry_plugin`, `eternal/containment_reset`. A hang, and a backend that ended with a non-zero code without
  recording why, are now recorded in `gauntlet-failures.json` (stage `start`).
- Home folder (`DECKY_HOME`, Windows): Gauntlet moves its root to its own folder with a one-time copy from `homebrew`
  (SHA-256 checked, committed by `settings/gauntlet-home.json`). The old folder is never changed or deleted, stays in use
  if the copy fails, and gets a current copy of the two reports for one release. Without `DECKY_HOME` nothing changes.
- Decky's plugin API is unchanged: plugins get the same `DECKY_*` variables (pointing at the new root once moved), and
  the backend's `initialize` takes the start event as an optional second argument.

## 4.0.0-pre1+eternal.5 and 3.3.1+eternal.4 (2026-12, pinned by Core)

- Installs: `file://` artifacts are percent-decoded (a ZIP in a path with spaces installs); renames in an install,
  update, rollback or uninstall are retried briefly on a Windows sharing violation; a top folder Windows cannot hold
  (trailing dot or space, `CON`/`NUL`/`COM1`/... names) is refused.
- Failure report: writes are serialized across the loader and the plugin backends (a lock file,
  `gauntlet-failures.json.lock`, plus a thread lock); temporary files are uniquely named.
- Frontend: the policy is read at start-up and cached, so hidden Store, Updater and Developer controls no longer
  flash in on the first render.

## Mark IV (2026-12)

Lines: `eternal/v3` (new, from `eternal/base` = Decky 3.3.1 + Playhub reconnect patch) for today's webpack Steam,
and `eternal/main` (Decky 4.x) for the ES-module Steam.

- Core is the only updater: `DECKY_CORE_MANAGED` (baked into CI builds) turns off Decky's update check, notices,
  self-update and test builds; the backend refuses them.
- Store: the catalogue URL is one switch (`DECKY_STORE_URL` / `eternal.storeUrl`, default upstream's); the store
  entry can be hidden (`DECKY_HIDE_STORE` / `eternal.hideStore`).
- Transactional plugin installs: staged next to `plugins/`, validated, then swapped in; the previous version is kept
  on failure, no half-installed or orphan folders. Uninstall moves the folder out in one rename.
- Failure report for Core Health: `settings/gauntlet-failures.json` (scan, load, start, frontend, install,
  uninstall).
- Quiet developer surfaces: `DECKY_QUIET_DEVELOPER` / `eternal.quietDeveloper` hides developer mode, test branches
  and console toggles from Decky's settings.
- Windows: the user name no longer needs a console session; read-only files no longer stop a plugin delete;
  `file:///C:/...` installs work; the install counter cannot fail an install.
- 3.x only: the double-encoded `Valve™` shared-context title from `eternal/base` is fixed; the updater parses
  `DECKY_NOCONSOLE` (the 4.x line had this already).
- CI: `eternal-build-windows.yml` builds `PluginLoader-win.exe` and `PluginLoader-win-noconsole.exe` on demand.

## Earlier

- `eternal/main`: reconnect patch ported to the 4.x injector; `DECKY_NOCONSOLE` parsed instead of `bool()`.
- `eternal/base`: Decky 3.3.1 with the Playhub reconnect patch by Andrea Sgarro (LoZazaMastro).
