"""Read-only access to the owner's Vaultwarden through the `rbw` CLI."""

import os
import shutil
import subprocess
from pathlib import Path

from .errors import CheckError

TIMEOUT_SECONDS = 20


def _rbw_path():
    # Schedulers often run with a short PATH that lacks the user's own bin folders.
    extra = [str(Path.home() / folder) for folder in (".local/bin", ".cargo/bin")]
    path = os.pathsep.join([os.environ.get("PATH", os.defpath), *extra])
    found = shutil.which("rbw", path=path)
    if not found:
        raise CheckError("rbw_missing", "The rbw command is not installed or not on PATH.")
    return found


def _environment():
    env = dict(os.environ)
    # rbw finds its agent socket here. Cron does not set it, and the vault would look locked.
    runtime = f"/run/user/{os.getuid()}"
    if not env.get("XDG_RUNTIME_DIR") and os.path.isdir(runtime):
        env["XDG_RUNTIME_DIR"] = runtime
    return env


def _run(rbw, *args):
    """Return (exit code, stdout). Errors never include rbw's output."""
    try:
        done = subprocess.run(
            [rbw, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            env=_environment(),
            start_new_session=True,  # no controlling terminal, so nothing can prompt on it
        )
        return done.returncode, done.stdout
    except subprocess.TimeoutExpired:
        pass  # raised below, so the partial output is not attached to our error
    raise CheckError(
        "rbw_timeout", f"rbw did not answer within {TIMEOUT_SECONDS} seconds."
    )


def read_credentials(item):
    rbw = _rbw_path()
    code, _ = _run(rbw, "unlocked")
    if code != 0:
        raise CheckError(
            "locked", "The password vault is locked. Run `rbw unlock` on the host."
        )

    values = []
    for what, args in (("username", ["--field", "username"]), ("password", [])):
        code, output = _run(rbw, "get", *args, "--", item)
        value = output.removesuffix("\n")
        if code != 0 or not value:
            raise CheckError(
                f"no_{what}",
                f"rbw could not read the {what} of vault item '{item}'. "
                "Check that exactly one item has this name.",
            )
        values.append(value)
    return tuple(values)
