# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What the files that a step reads hold, at one moment.

Every build reads and hashes all of its sources again (about 0.2 s), so no file time decides what is out of date. The times
are used for one thing: to notice that a file changed between that reading and the end of the step that read it too.
"""
import hashlib
import os
import re
import time

# A file that was written less than this long ago may be written once more without a new time: the clock of a file system
# ticks every few milliseconds.
TICK = 20_000_000

INCLUDE = re.compile(rb'\binclude(?:_str|_bytes)?!\s*[(\[{]\s*"([^"\n]*)"')


class Changed(Exception):
    """A source changed while it was being built, so what was built may be from either text."""


def state_of(path):
    """What changes when a file is written, or None if there is none. It follows links, as the compiler does."""
    try:
        state = os.stat(path)
    except OSError:
        return None
    return state.st_mtime_ns, state.st_ctime_ns, state.st_size, state.st_ino


def files_below(folder, enter=None, above=()):
    """(path from the folder, path) of each file below a folder, in order. A link to a folder is followed, but not in circles.
    `enter` says of the path of a folder in it whether to look inside."""
    real = os.path.realpath(folder)
    if real in above:
        return
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return
    for entry in entries:
        if entry.is_dir():
            if enter and not enter(entry.name):
                continue
            inside = (lambda inner, name=entry.name: enter(f"{name}/{inner}")) if enter else None
            for inner, path in files_below(entry.path, inside, (*above, real)):
                yield f"{entry.name}/{inner}", path
        else:
            yield entry.name, entry.path


class Reader:
    """Reads each file once in a build, however many steps read it."""

    def __init__(self):
        self.known = {}

    def read(self, path):
        """(hash, state, files that it includes) of a file; a hash of None says that there is no such file."""
        path = str(path)
        if path not in self.known:
            self.known[path] = self._read(path)
        return self.known[path]

    @staticmethod
    def _read(path):
        while True:
            state = state_of(path)
            if state is None:
                return None, None, ()
            if time.time_ns() - max(state[0], state[1]) < TICK:
                time.sleep(TICK / 1e9)
                state = state_of(path)
            try:
                with open(path, "rb") as file:
                    text = file.read()
            except OSError:
                return None, None, ()
            if state == state_of(path):
                included = INCLUDE.findall(text) if b"include" in text else ()
                return hashlib.sha256(text).hexdigest(), state, tuple(name.decode("utf-8", "replace") for name in included)


class Sources:
    """The files that one step reads: their names, as the step sees them, and their contents."""

    def __init__(self, reader):
        self.reader = reader
        self.hashes, self.paths, self.folders, self.states = {}, {}, [], {}

    def add_file(self, path, name):
        digest, state, _ = self.reader.read(path)
        self.hashes[name] = digest
        self.paths[name] = str(path)
        self.states[name] = state
        return self

    def add_folder(self, folder, name, enter=None):
        """Every file below the folder, but for the folders in it that `enter` refuses. A new file is a change too."""
        self.folders.append((folder, name, enter))
        for inner, path in files_below(folder, enter):
            self.add_file(path, f"{name}/{inner}")
            for included in self.reader.read(path)[2]:
                self._add_included(folder, name, path, included)
        return self

    def _add_included(self, folder, name, path, included):
        """A file that `include_str!` names is read too, and nothing keeps that inside the crate's folder."""
        other = os.path.normpath(os.path.join(os.path.dirname(path), included))
        inner = os.path.relpath(other, folder)
        if inner.startswith("..") or os.path.isabs(inner):
            self.add_file(other, f"{name}/{inner}".replace(os.sep, "/"))

    def parts(self):
        return sorted(self.hashes.items())

    def check(self):
        """Raises Changed if a file was written, added or removed since it was read."""
        for name, path in self.paths.items():
            if state_of(path) != self.states[name]:
                raise Changed(path)
        for folder, name, enter in self.folders:
            for inner, path in files_below(folder, enter):
                if f"{name}/{inner}" not in self.paths:
                    raise Changed(path)
