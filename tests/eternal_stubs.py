"""Stubs for modules a packaged build has but a bare test environment may not (setproctitle)."""
import sys
import types


def install():
    if "setproctitle" not in sys.modules:
        try:
            import setproctitle  # noqa: F401
        except ImportError:
            stub = types.ModuleType("setproctitle")
            stub.setproctitle = lambda *a, **k: None
            stub.setthreadtitle = lambda *a, **k: None
            stub.getproctitle = lambda: ""
            sys.modules["setproctitle"] = stub
