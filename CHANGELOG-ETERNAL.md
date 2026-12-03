# Eternal-Gauntlet changelog

Fork changes only; upstream's history is in git. Both lines carry the same layers unless noted.
See ETERNAL.md for details.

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
