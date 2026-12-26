import os
import sys


def pytest_unconfigure(config):
    # The native call library aborts in its threads during a normal exit and hides the real exit code.
    if "ntgcalls" in sys.modules:
        sys.stdout.flush()
        os._exit(int(getattr(config, "exit_code", 0)))


def pytest_sessionfinish(session, exitstatus):
    session.config.exit_code = exitstatus
