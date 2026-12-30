#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Compare a rebuilt Rattle compiler with the compiler in an official release archive."""

import argparse
import gzip
import lzma
import posixpath
import re
import stat
import sys
import tarfile
import zipfile
import zlib


CHUNK = 1 << 20
LINUX = "rattle-x86_64-linux/rattle"
WINDOWS = "rattle-x86_64-windows/rattle.exe"
SHORT = re.compile(r"~[0-9]")


class Ended(int):
    """The byte where one stream ended while the other went on: `side` is the stream that ended ("released" or
    "rebuilt") and `extra` the number of bytes that the other one still has."""

    def __new__(cls, offset, side, extra):
        self = super().__new__(cls, offset)
        self.side, self.extra = side, extra
        return self


def difference(released, rebuilt):
    """Return the first differing byte (zero based), or None for identical streams. If one stream only ends too early,
    the result is an `Ended` that says which one and by how many bytes."""
    offset = 0
    while True:
        a, b = released.read(CHUNK), rebuilt.read(CHUNK)
        if a != b:
            for index, (left, right) in enumerate(zip(a, b)):
                if left != right:
                    return offset + index
            side, longer, rest = ("released", b, rebuilt) if len(a) < len(b) else ("rebuilt", a, released)
            extra = len(longer) - min(len(a), len(b))
            while chunk := rest.read(CHUNK):
                extra += len(chunk)
            return Ended(offset + min(len(a), len(b)), side, extra)
        if not a:
            return None
        offset += len(a)


def describe(member, mismatch):
    """What to print for a first difference at byte `mismatch` of `member`."""
    if isinstance(mismatch, Ended):
        who, other = ("the released file", "the rebuilt one") if mismatch.side == "released" else (
            "the rebuilt file", "the released one")
        return (f"{member}: {who} is shorter: it ends at byte {int(mismatch)} (zero based) and {other} has "
                f"{mismatch.extra} more byte{'' if mismatch.extra == 1 else 's'}")
    return f"{member} differs at byte {mismatch} (zero based)"


class Members:
    """Refuses a member that unpacking could write over another one, or outside the folder it is unpacked in: what is
    compared has to be what every unpacker leaves at that path. Names that differ only in case, or in a `.`, a `//`, a
    backslash or a trailing dot or space, are one file to some unpacker or file system."""

    def __init__(self, compiler):
        self.compiler, self.top = compiler, compiler.split("/")[0]
        self.names, self.links = set(), set()

    def add(self, name, folder, link=None):
        parts = (name[:-1] if folder and name.endswith("/") else name).split("/")
        # `RATTLE~1` is the short name that Windows may give another file
        if any(p in ("", ".", "..") or p[-1] in ". " or "\\" in p or ":" in p or SHORT.search(p) for p in parts):
            raise ValueError(f"archive has a member whose name is not plain: {name!r}")
        key = "/".join(parts).casefold()
        if key in self.names:
            raise ValueError(f"{self.compiler if key == self.compiler else name!r} appears more than once")
        self.names.add(key)
        if link is not None:
            # the release links a file to its neighbor (std/core.rts to core.rto); nothing else is taken
            if (posixpath.basename(link) != link or link in ("", ".", "..") or "\\" in link
                    or key in (self.top, self.compiler)):
                raise ValueError(f"archive has a link that does not stay beside its file: {name!r} -> {link!r}")
            self.links.add(key)

    def end(self):
        for name in self.names:
            parts = name.split("/")
            if any("/".join(parts[:i]) in self.links for i in range(1, len(parts))):
                raise ValueError(f"archive has a member below a link: {name!r}")


class Zeros:
    """A stream that remembers where its last byte that is not zero ends."""

    def __init__(self, stream):
        self.stream, self.read_so_far, self.last = stream, 0, 0

    def read(self, size=-1):
        data = self.stream.read(size)
        kept = len(data.rstrip(b"\0"))
        if kept:
            self.last = self.read_so_far + kept
        self.read_so_far += len(data)
        return data


def compare_tar(archive, rebuilt):
    open_compressed = lzma.open if str(archive).endswith(".tar.xz") else gzip.open
    with open_compressed(archive, "rb") as raw, tarfile.open(fileobj=(compressed := Zeros(raw)), mode="r|") as tar:
        seen = False
        mismatch = None
        members = Members(LINUX)
        for member in tar:
            if member.name == LINUX and not member.isfile():
                raise ValueError(f"{LINUX} must be a nonempty regular file")
            if not (member.isfile() or member.isdir() or member.issym()):
                raise ValueError(f"archive has a member that is not a file, folder or symbolic link: {member.name!r}")
            members.add(member.name, member.isdir(), member.linkname if member.issym() else None)
            if member.name != LINUX:
                continue
            if not member.isfile() or not member.size:
                raise ValueError(f"{LINUX} must be a nonempty regular file")
            seen = True
            with tar.extractfile(member) as released:
                mismatch = difference(released, rebuilt)
        # Finish reading the compressed stream so the decompressor checks its trailer.
        while compressed.read(CHUNK):
            pass
        members.end()
        # tarfile stops without a word at a header that it cannot read; another unpacker may go on past it
        if compressed.last > tar.offset:
            raise ValueError("archive has data after its last member")
        if not seen:
            raise ValueError(f"archive has no {LINUX}")
        return LINUX, mismatch


def compare_zip(archive, rebuilt):
    with zipfile.ZipFile(archive) as package:
        seen = Members(WINDOWS)
        for member in package.infolist():
            kind = stat.S_IFMT(member.external_attr >> 16)
            if kind not in (0, stat.S_IFREG, stat.S_IFDIR) and member.filename != WINDOWS:
                raise ValueError(f"archive has a member that is not a file or folder: {member.filename!r}")
            # 0x7075 is a second name for the member, which some unpackers take
            extra = member.extra
            while len(extra) >= 4:
                if extra[:2] == b"\x75\x70":
                    raise ValueError(f"archive has a member with a second name: {member.filename!r}")
                extra = extra[4 + int.from_bytes(extra[2:4], "little"):]
            seen.add(member.orig_filename, member.is_dir())
            with package.open(member):  # zipfile refuses a local header that names another file
                pass
        seen.end()
        members = [member for member in package.infolist() if member.filename == WINDOWS]
        if len(members) != 1:
            raise ValueError(f"archive must contain exactly one {WINDOWS}")
        member = members[0]
        kind = stat.S_IFMT(member.external_attr >> 16)
        if member.is_dir() or kind not in (0, stat.S_IFREG) or not member.file_size:
            raise ValueError(f"{WINDOWS} must be a nonempty regular file")
        with package.open(member) as released:
            mismatch = difference(released, rebuilt)
            # Finish reading even on a mismatch so zipfile also checks this member's CRC.
            while released.read(CHUNK):
                pass
        return WINDOWS, mismatch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", help="official Linux .tar.xz or .tar.gz, or Windows .zip package")
    parser.add_argument("rebuilt", help="locally rebuilt rattle or rattle.exe")
    args = parser.parse_args()
    try:
        if args.archive.endswith((".tar.xz", ".tar.gz")):
            compare = compare_tar
        elif args.archive.endswith(".zip"):
            compare = compare_zip
        else:
            raise ValueError("archive must be .tar.xz, .tar.gz, or .zip")
        with open(args.rebuilt, "rb") as rebuilt:
            member, mismatch = compare(args.archive, rebuilt)
    except (OSError, EOFError, ValueError, RuntimeError, tarfile.TarError, zipfile.BadZipFile, zlib.error, lzma.LZMAError) as error:
        print(f"compare-compiler: {error}", file=sys.stderr)
        return 2
    if mismatch is not None:
        print(describe(member, mismatch))
        return 1
    print(f"{member}: same")
    return 0


if __name__ == "__main__":
    sys.exit(main())
