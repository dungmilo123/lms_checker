"""Saved state. One file holds the snapshot and the news queue.

Replacing that one file is what makes "save the snapshot" and "queue its
changes" a single step: a crash leaves either both old or both new.
"""

import fcntl
import json
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import xdg_dir

VERSION = 1
SHAPE = {
    "id": str,
    "next_seq": int,
    "baseline": bool,
    "courses": dict,
    "deadlines": (dict, type(None)),
    "failures": dict,
    "queue": list,
}


class StateCorrupt(Exception):
    pass


class UnknownBatch(Exception):
    pass


def new_state():
    return {
        "version": VERSION,
        "id": secrets.token_hex(4),  # makes batch ids from a lost state file invalid
        "next_seq": 1,
        "baseline": False,
        "courses": {},
        "deadlines": None,  # None until the deadline list was read once
        "failures": {},
        "queue": [],
    }


def add_news(state, kind, summary, **details):
    state["queue"].append(
        {
            "seq": state["next_seq"],
            "kind": kind,
            "summary": summary,
            "found_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **details,
        }
    )
    state["next_seq"] += 1


def batch_id(state):
    queue = state["queue"]
    return f"{state['id']}-{queue[0]['seq']}-{queue[-1]['seq']}" if queue else None


def acknowledge(state, batch):
    """Remove the items of one batch. Repeating it is harmless. Return how many were removed."""
    match = re.fullmatch(r"([0-9a-f]{8})-([1-9]\d*)-([1-9]\d*)", batch, re.ASCII)
    if not match or match[1] != state["id"]:
        raise UnknownBatch
    first, last = int(match[2]), int(match[3])
    if not first <= last < state["next_seq"]:
        raise UnknownBatch
    before = len(state["queue"])
    state["queue"] = [item for item in state["queue"] if not first <= item["seq"] <= last]
    return before - len(state["queue"])


class Store:
    def __init__(self):
        self.dir = xdg_dir("XDG_STATE_HOME", ".local/state")
        self.path = self.dir / "state.json"

    def prepare(self):
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.dir.chmod(0o700)

    @contextmanager
    def _lock(self, name, flags=0):
        fd = os.open(self.dir / name, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | flags)
            yield
        finally:
            os.close(fd)

    @contextmanager
    def run_lock(self):
        """Held for a whole check. Yields False when another check holds it."""
        try:
            lock = self._lock("check.lock", fcntl.LOCK_NB)
            lock.__enter__()
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            lock.__exit__(None, None, None)

    def load(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return new_state()
        try:
            state = json.loads(raw)
        except ValueError:
            raise StateCorrupt(f"{self.path} is not valid JSON") from None
        if (
            not isinstance(state, dict)
            or state.get("version") != VERSION
            or not all(isinstance(state.get(key), kind) for key, kind in SHAPE.items())
        ):
            raise StateCorrupt(f"{self.path} does not have the expected content")
        return state

    def _save(self, state):
        temporary = self.dir / "state.json.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
        with open(fd, "w", encoding="utf-8") as file:
            os.fchmod(fd, 0o600)
            json.dump(state, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(fd)
        os.replace(temporary, self.path)
        directory = os.open(self.dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    @contextmanager
    def update(self):
        """Load, let the caller change, then save. Saves nothing if the caller raises.

        The lock is short, so `ack` works while a check is reading the LMS.
        """
        with self._lock("state.lock"):
            state = self.load()
            yield state
            self._save(state)

    def repair(self):
        """Start again from an empty state if the file is damaged. Keep the damaged file."""
        with self._lock("state.lock"):
            try:
                self.load()
                return
            except StateCorrupt:
                pass
            backup = self.dir / f"state-damaged-{secrets.token_hex(4)}.json"
            os.link(self.path, backup)
            state = new_state()
            add_news(
                state,
                "failure",
                f"The saved state was damaged and has been reset. Changes since the last report "
                f"may be missing. The damaged file is kept at {backup}.",
                failure="state",
            )
            self._save(state)
