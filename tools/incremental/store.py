# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Where build.py keeps the results of its steps, for all the worktrees of one user.

A result is found by its key alone: a hash of the files of the checkout that the step reads (build.py says what that is).
What the step's tools read beside those — the Rust that builds AnTT, for one — is not in the key. `find` reads every kept
file and checks its content, so a result never goes out of date: it is only no longer asked for, and when the folder grows
past its limit, what nobody asked for the longest goes first.

    results/KEY.json   the names, sizes and hashes of the files that a step wrote, and how long it took
    files/SHA.ENDING   each file under the hash of its content, read-only
    tmp/               what a step is writing; a build that was cut off leaves only this behind
    cargo/             the folder that Cargo builds AnTT in (antt.py)
    lock               shared by every running build; only its sole holder may remove files

A step's files get their names after the step has ended well, and the record in results/ comes last. So a build that is cut
off leaves no half result, and two builds that make the same result at once both end up with it.
"""
import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows, where only the tests run
    fcntl = None

# A result that took this many seconds is removed only when no quicker one is left to remove.
COSTLY = 60

# The file that says a folder is this tool's store. `shrink` empties tmp/ and removes what no record names, so it only
# ever runs on a folder that carries this marker: a folder named as the store that has it not, and is not new or empty,
# is somebody else's (a home folder with its own tmp/, say), and is left alone.
MARKER = "rattle-incremental-store"


class NotAStore(Exception):
    """The folder named as the store is not this tool's and is not empty, so nothing is made in it and nothing removed."""


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def key_of(parts):
    """The hash of a list of texts, numbers and lists. JSON marks where each part ends, so no two lists read alike."""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()


def used(state):
    """The space a file takes, as `Store._listed` counts it."""
    return state.st_blocks * 512 if hasattr(state, "st_blocks") else state.st_size


class File:
    """A file of the store, or one that a step may read, with the hash of its content."""

    def __init__(self, path, sha):
        self.path, self.sha = str(path), sha


class Lock:
    """A lock on a file, which the system frees when the process ends, however it ends."""

    def __init__(self, path):
        self.file = open(path, "a+b")  # noqa: SIM115 (closed by `close`)

    def share(self):
        if fcntl:
            fcntl.flock(self.file, fcntl.LOCK_SH)

    def take(self, wait=True):
        """Whether this is now the only holder. Without `wait`, it is false if there is another."""
        if fcntl:
            try:
                fcntl.flock(self.file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                return False
        return True

    def close(self):
        self.file.close()


class Store:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        marker = self.folder / MARKER
        if not marker.exists():
            # Only a new or empty folder becomes a store; any other folder without the marker is left alone, so that
            # `shrink` cannot empty a tmp/ or remove files that belong to somebody else.
            if self.folder.exists() and any(self.folder.iterdir()):
                raise NotAStore(f"{self.folder} is not a store of this tool (it has no {MARKER}) and is not empty, so it is "
                                "left alone. Name a folder of its own with --store or RATTLE_BUILD_STORE; a store folder "
                                "of an earlier version of this tool can be removed and is made anew.")
            self.folder.mkdir(parents=True, exist_ok=True)
            marker.write_text("The store of tools/incremental: results/, files/, tmp/ and cargo/ live here, and only a\n"
                              "folder with this marker is ever shrunk. Nothing else belongs in it.\n", encoding="utf-8")
        self.results, self.files, self.tmp = (self.folder / name for name in ("results", "files", "tmp"))
        for path in (self.results, self.files, self.tmp):
            path.mkdir(parents=True, exist_ok=True)
        self.lock = Lock(self.folder / "lock")
        self.lock.share()

    def close(self):
        self.lock.close()

    def scratch(self):
        """A new folder for what a step writes. It is on the same disk as files/, so its files can be renamed into that."""
        return Path(tempfile.mkdtemp(dir=self.tmp))

    def find(self, key):
        """The files that are kept under this key, by role, or None. A file whose content is not what was kept doesn't count,
        whatever its size or time say."""
        record = self.results / f"{key}.json"
        try:
            files = json.loads(record.read_text(encoding="utf-8"))["files"]
            found = {}
            for role, (name, sha, size, _) in files.items():
                path = self.files / name
                if path.stat().st_size != size or sha256_of(path) != sha:
                    return None
                found[role] = File(path, sha)
            os.utime(record)  # The time of its last use, for `shrink`.
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return found

    def put(self, key, written, seconds=0.0):
        """Keep what a step wrote (paths by role), and return it as `find` does."""
        files, found = {}, {}
        for role, path in written.items():
            path = Path(path)
            sha = sha256_of(path)
            place = self.files / (sha + path.suffix)
            path.chmod(0o555)
            # Another build may have put the same content here. The new file takes its place, with a time of its own, so the
            # records that name the old one no longer hold. Keeping the old one, if it is sound, spares those steps.
            kept = self._sound(place, sha)
            if not kept:
                os.replace(path, place)
            state = place.stat()
            files[role] = (place.name, sha, state.st_size, state.st_mtime_ns)
            found[role] = File(place, sha)
        record = self.results / f"{key}.json"
        draft = self.tmp / f"{key}.{os.getpid()}.{time.monotonic_ns()}"
        draft.write_text(json.dumps({"files": files, "seconds": round(seconds, 2)}), encoding="utf-8")
        os.replace(draft, record)
        return found

    @staticmethod
    def _sound(place, sha):
        try:
            return sha256_of(place) == sha
        except OSError:
            return False

    def size(self):
        return sum(size for _, size in self._listed(self.folder))

    @staticmethod
    def _listed(folder):
        """Every file below a folder with the space that it takes. A file with two names counts once."""
        seen = set()
        for base, _, names in os.walk(folder):
            for name in names:
                path = os.path.join(base, name)
                try:
                    state = os.lstat(path)
                except OSError:
                    continue
                if (state.st_dev, state.st_ino) not in seen:
                    seen.add((state.st_dev, state.st_ino))
                    yield path, used(state)

    def shrink(self, limit):
        """Remove what builds that were cut off left behind and, if the folder takes more than `limit` bytes, what was used longest ago.
        Returns the bytes that were freed. It does nothing while another build runs, which may be about to read any file."""
        if not self.lock.take(wait=False):
            self.lock.share()
            return 0
        try:
            before = self.size()
            for path in self.tmp.iterdir():
                shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)
            self._shrink_results(limit)
            return max(0, before - self.size())
        finally:
            self.lock.share()

    def _shrink_results(self, limit):
        records, holders = [], {}
        for path in self.results.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                names = {entry[0] for entry in record["files"].values()}
                records.append((record["seconds"] >= COSTLY, path.stat().st_mtime_ns, path, names))
            except (OSError, ValueError, KeyError, TypeError):
                path.unlink(missing_ok=True)
                continue
            for name in names:
                holders[name] = holders.get(name, 0) + 1
        for path in self.files.iterdir():
            if path.name not in holders:
                path.unlink(missing_ok=True)

        total = self.size()
        if total <= limit:
            return
        cheap = sorted(r for r in records if not r[0])
        for _, _, path, names in cheap:
            if total <= limit * 0.8:  # Some room, so that not every build has to remove a little.
                return
            total -= self._drop(path, names, holders)
        if total > limit and (self.folder / "cargo").is_dir():
            shutil.rmtree(self.folder / "cargo", ignore_errors=True)
            total = self.size()
        for _, _, path, names in sorted(r for r in records if r[0]):
            if total <= limit:
                return
            total -= self._drop(path, names, holders)

    def _drop(self, record, names, holders):
        """Remove a record and the files that no other record names. The record goes first, so no record lacks a file."""
        freed = 0
        try:
            freed += used(record.stat())
        except OSError:
            pass
        record.unlink(missing_ok=True)
        for name in names:
            holders[name] -= 1
            if not holders[name]:
                path = self.files / name
                try:
                    state = path.stat()
                    freed += used(state)
                    path.unlink()
                except OSError:
                    pass
        return freed
