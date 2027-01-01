import argparse
import json
import signal
import sys
from pathlib import Path

from .errors import CheckError
from .state import StateCorrupt, Store, UnknownBatch, acknowledge, batch_id

EXIT_NEWS = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOTHING = 10
MAX_RUN_SECONDS = 15 * 60


class Interrupted(BaseException):
    """Not an Exception, so that no step mistakes it for its own failure."""


def _interrupt(number, _frame):
    raise Interrupted(signal.Signals(number).name)


def _describe(error):
    """Turn an unexpected error into a CheckError.

    Its own message is left out on purpose, because it could hold a secret or a ticket URL.
    """
    if isinstance(error, CheckError):
        return error
    if isinstance(error, Interrupted):
        reason = str(error)
        if reason == "SIGALRM":
            return CheckError(reason, f"The check was stopped after {MAX_RUN_SECONDS // 60} minutes.")
        return CheckError(reason, f"The check was stopped from outside ({reason}).")
    name = type(error).__name__
    if isinstance(error, ModuleNotFoundError):
        return CheckError(name, "A Python package is missing. Run `uv sync --no-dev` in the repository.")
    trace = error.__traceback__
    while trace and trace.tb_next:
        trace = trace.tb_next
    place = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}" if trace else "?"
    return CheckError(f"{name}@{place}", f"The check crashed: {name} at {place}.")


def check(store):
    store.prepare()
    with store.run_lock() as acquired:
        if acquired:
            signal.signal(signal.SIGALRM, _interrupt)
            signal.signal(signal.SIGTERM, _interrupt)
            signal.alarm(MAX_RUN_SECONDS)
            try:
                store.repair()
                from . import checker

                checker.run(store)
                signal.alarm(0)
            except (Exception, Interrupted) as error:
                signal.alarm(0)
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                from .changes import apply_failures

                with store.update() as state:
                    apply_failures(state, {"check": _describe(error)}, set())
        else:
            # The running check reports its own result; the next scheduled run picks it up.
            print("Another check is still running.", file=sys.stderr)
        waiting = len(store.load()["queue"])
    print(f"{waiting} unacknowledged news item(s).", file=sys.stderr)
    return EXIT_NEWS if waiting else EXIT_NOTHING


def report(store):
    state = store.load()
    json.dump(
        {"batch_id": batch_id(state), "count": len(state["queue"]), "items": state["queue"]},
        sys.stdout, ensure_ascii=False, indent=2,
    )
    print()
    return 0


def ack(store, batch):
    try:
        if not store.path.exists():
            raise UnknownBatch
        with store.update() as state:
            removed = acknowledge(state, batch)
    except UnknownBatch:
        print("Unknown batch id. Nothing was cleared.", file=sys.stderr)
        return EXIT_USAGE
    print(f"Cleared {removed} item(s).", file=sys.stderr)
    return 0


def retry_login(store):
    paused = False
    if store.path.exists():
        with store.update() as state:
            paused = state.pop("rejected_login", None) is not None
    print(
        "The next check will try to sign in once." if paused else "Sign-in is not paused.",
        file=sys.stderr,
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="lms-checker", description="One-shot checker for the HCMUT Moodle LMS."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="read the LMS once; exit 0 with news, 10 without")
    commands.add_parser("report", help="print unacknowledged news as JSON; changes nothing")
    commands.add_parser("ack", help="clear one reported batch").add_argument("batch_id")
    commands.add_parser(
        "retry-login", help="let the next check submit rejected credentials once more"
    )
    args = parser.parse_args(argv)
    store = Store()
    try:
        if args.command == "check":
            return check(store)
        if args.command == "report":
            return report(store)
        if args.command == "retry-login":
            return retry_login(store)
        return ack(store, args.batch_id)
    except StateCorrupt as error:
        print(f"{error}. The next check repairs it.", file=sys.stderr)
    except Exception as error:
        detail = f": {error.strerror}: {error.filename}" if isinstance(error, OSError) else ""
        print(f"Failed ({type(error).__name__}{detail}).", file=sys.stderr)
    return EXIT_ERROR
