# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""The files that the tools read and write. Each function here keeps a tool inside the folders it was given: a file is written
as a new one that takes the old one's place (so a link that stands there is replaced, and what it leads to is left alone), and on
Linux and macOS the folders on the way to it are opened one after the other without following a link."""

import contextlib
import os
import shutil
import stat
import sys

_HELD = os.name == "posix" and os.open in os.supports_dir_fd
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# (to pass through a folder needs no right to list it: O_PATH, where the system has it, asks for none)
_PASS = getattr(os, "O_PATH", os.O_RDONLY) | getattr(os, "O_DIRECTORY", 0)


def within(path, folder):
    """Whether 'path' is 'folder' or lies in it, both with their links resolved."""
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(os.path.join(folder, ""))


def overlap(a, b):
    """Whether one of the two folders lies in the other, links resolved: removing the one would remove some of the other."""
    return within(a, b) or within(b, a)


def one_line(text):
    """'text' with every control character and line end written as an escape, so that a file's name cannot begin a line of output."""
    return "".join(
        c.encode("unicode_escape").decode("ascii")
        if c < " " or "\x7f" <= c <= "\x9f" or c in "\u2028\u2029"
        else c
        for c in text
    )


def refuse_links(root, path):
    """Raises OSError if 'path', 'root', or a folder between the two is a symbolic link."""
    below = os.path.relpath(path, root)
    if below == os.pardir or below.startswith(os.pardir + os.sep):
        raise OSError(f"{one_line(path)} is not under {one_line(root)}")
    at = root
    for part in [None, *([] if below == os.curdir else below.split(os.sep))]:
        at = at if part is None else os.path.join(at, part)
        if os.path.islink(at):
            raise OSError(f"{one_line(at)} is a symbolic link: nothing is written through one")


@contextlib.contextmanager
def _folder_of(path):
    """(a descriptor of the folder that holds 'path', the name in it), or (None, path) where the system has no such calls.
    'path' is one whose folders are no links (a resolved one): a folder that has become a link since is refused."""
    if not _HELD:
        yield None, path
        return
    folder, name = os.path.split(os.path.abspath(path))
    held = os.open(os.sep, _PASS)
    try:
        for part in filter(None, folder.split(os.sep)):
            below = os.open(part, _PASS | _NOFOLLOW, dir_fd=held)
            os.close(held)
            held = below
        yield held, name
    finally:
        os.close(held)


def read_text(path, encoding="utf-8", newline=None, errors=None):
    """The text of the regular file at 'path', a resolved path. A link or a special file there raises OSError."""
    with _folder_of(path) as (held, name):
        flags = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        handle = os.open(name, flags, dir_fd=held)
    with open(handle, encoding=encoding, newline=newline, errors=errors) as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"{one_line(path)} is no regular file")
        return f.read()


MOST_SOURCE = 64 << 20  # characters: many times the longest text of the tree


def read_source(path, most=MOST_SOURCE):
    """The text of a source file, which may be a link: what it leads to has to be a regular file (no pipe, no device that never
    ends) of at most 'most' characters; else OSError."""
    with open(os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)), encoding="utf-8") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"{one_line(path)} is no regular file")
        text = f.read(most + 1)
    if len(text) > most:
        raise OSError(f"{one_line(path)} is longer than {most} characters")
    return text


def write(path, data, mode=None, newline=None):
    """Gives 'path' the contents 'data' (text or bytes): written beside it under a new name and moved into its place. 'path' is
    a resolved path, or one in a folder that the tool made. 'mode' is the new file's permissions (else those of a new file)."""
    with _folder_of(path) as (held, name):
        beside = f".writing-{os.urandom(8).hex()}"
        if held is None:
            beside = os.path.join(os.path.dirname(path), beside)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        handle = os.open(beside, flags, 0o666 if mode is None else 0o600, dir_fd=held)
        try:
            raw = isinstance(data, bytes)
            text = {} if raw else {"encoding": "utf-8", "newline": newline}
            with open(handle, "wb" if raw else "w", **text) as f:
                f.write(data)
                if mode is not None and _HELD:
                    os.fchmod(f.fileno(), mode)
            os.replace(beside, name, src_dir_fd=held, dst_dir_fd=held)
        except BaseException:
            os.unlink(beside, dir_fd=held)
            raise


def stale_line(work, tag, line):
    """For a run that ended before it had made 'work' ready: the line that an earlier run left in work/out/line.txt, which begins
    with 'tag', is replaced by 'line', so that it is not read as this run's. Anything else there is left alone."""
    path = os.path.join(os.path.realpath(work), "out", "line.txt")
    try:
        if read_text(path, errors="replace").startswith(tag):
            write(path, line + "\n")
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"{one_line(path)} is left as it was: {one_line(str(e))}", file=sys.stderr)


def private_dir(path):
    """Makes the folder 'path' for this user alone, or takes the one that is there if it is this user's and no other user can
    write into it; raises OSError otherwise. For a folder under a temporary folder that other users share."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with contextlib.suppress(FileExistsError):
        os.mkdir(path, 0o700)
    said = os.lstat(path)
    if os.name == "posix" and not (
        stat.S_ISDIR(said.st_mode)
        and said.st_uid == os.getuid()
        and not said.st_mode & 0o022
    ):
        raise OSError(f"{one_line(path)} is not a folder of this user's alone")


def clear(path):
    """Removes what stands at 'path': a folder with all in it, or a file or link by itself. Nothing there is no fault; anything
    that cannot be removed is one, so that a tool never writes into what it meant to remove."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)


def copy(source, to):
    """shutil.copy of one file, written as 'write' writes: what a link at 'to' leads to is left alone."""
    with open(source, "rb") as f:
        write(to, f.read(), mode=stat.S_IMODE(os.fstat(f.fileno()).st_mode))
