from ..enums import UserType
import os, sys

def chown(path : str,  user : UserType = UserType.HOST_USER, recursive : bool = True) -> bool:
    return True # Stubbed

def chmod(path : str, permissions : int, recursive : bool = True) -> bool:
    return True # Stubbed

def file_owner(path : str) -> UserType|None:
    return UserType.HOST_USER # Stubbed

def get_home_path(user : UserType = UserType.HOST_USER) -> str:
    return os.path.expanduser("~") # Mostly stubbed

def setgid(user : UserType = UserType.HOST_USER):
    pass # Stubbed

def setuid(user : UserType = UserType.HOST_USER):
    pass # Stubbed

async def service_active(service_name : str) -> bool:
    return True # Stubbed

async def service_stop(service_name : str) -> bool:
    return True # Stubbed

async def service_start(service_name : str) -> bool:
    return True # Stubbed

async def service_restart(service_name : str, block : bool = True) -> bool:
    if service_name == "plugin_loader":
        sys.exit(42)

    return True # Stubbed

def _login_name() -> str:
    # os.getlogin() needs a console session; it raises OSError when Decky runs without one
    # (no-console build started by a scheduled task, service or another app's process).
    try:
        return os.getlogin()
    except OSError:
        pass
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        pass
    return os.getenv("USERNAME") or "user"

def get_effective_username() -> str:
    return _login_name()

def get_username() -> str:
    return _login_name()

def get_privileged_path() -> str:
    '''On windows, privileged_path is equal to unprivileged_path'''
    return get_unprivileged_path()

def get_legacy_unprivileged_path() -> str:
    '''Upstream's homebrew folder: UNPRIVILEGED_PATH, else PRIVILEGED_PATH, else ~\\homebrew'''
    path = os.getenv("UNPRIVILEGED_PATH")

    if path == None:
        path = os.getenv("PRIVILEGED_PATH", os.path.join(os.path.expanduser("~"), "homebrew"))

    return path

def get_unprivileged_path() -> str:
    # Eternal-Gauntlet: its own home folder (DECKY_HOME) once migrated, else upstream's (eternal_home.py)
    from ..eternal_home import resolve
    path = resolve(get_legacy_unprivileged_path())

    os.makedirs(path, exist_ok=True)

    return path

def get_unprivileged_user() -> str:
    return os.getenv("UNPRIVILEGED_USER") or _login_name()

async def restart_webhelper() -> bool:
    return True # Stubbed

async def close_cef_socket():
    return # Stubbed