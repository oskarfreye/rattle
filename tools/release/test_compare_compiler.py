# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

import io
import lzma
from pathlib import Path
import stat
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from compare_compiler import LINUX, WINDOWS, compare_tar, compare_zip, describe, difference


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def tar_archive(self, names, binary=b"first\x00last", compression="gz"):
        archive = self.directory / f"release.tar.{compression}"
        with tarfile.open(archive, f"w:{compression}") as package:
            for name in names:
                member = tarfile.TarInfo(name)
                member.size = len(binary)
                package.addfile(member, io.BytesIO(binary))
        return archive

    def zip_archive(self, names, binary=b"first\x00last"):
        archive = self.directory / "release.zip"
        with zipfile.ZipFile(archive, "w") as package, warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
            for name in names:
                package.writestr(name, binary)
        return archive

    def test_equal_or_first_difference_across_chunks(self):
        with patch("compare_compiler.CHUNK", 3):
            self.assertIsNone(difference(io.BytesIO(b"abcde"), io.BytesIO(b"abcde")))
            self.assertEqual(difference(io.BytesIO(b"abcdg"), io.BytesIO(b"abcdf")), 4)
            self.assertEqual(difference(io.BytesIO(b"abcdef"), io.BytesIO(b"abcde")), 5)
            self.assertEqual(difference(io.BytesIO(b"abcde"), io.BytesIO(b"abcdef")), 5)

    def test_a_file_that_only_ends_too_early_is_said_to_be_shorter_and_by_how_much(self):
        with patch("compare_compiler.CHUNK", 3):
            short = difference(io.BytesIO(b"abcdefgh"), io.BytesIO(b"abcde"))
            self.assertEqual((int(short), short.side, short.extra), (5, "rebuilt", 3))
            long = difference(io.BytesIO(b"ab"), io.BytesIO(b"abcdefg"))
            self.assertEqual((int(long), long.side, long.extra), (2, "released", 5))
            self.assertNotIsInstance(difference(io.BytesIO(b"abcdg"), io.BytesIO(b"abcdf")), type(short))
        self.assertEqual(describe("rattle", short), "rattle: the rebuilt file is shorter: it ends at byte 5 "
                         "(zero based) and the released one has 3 more bytes")
        self.assertIn("the released file is shorter", describe("rattle", long))
        self.assertIn("5 more bytes", describe("rattle", long))
        self.assertEqual(describe("rattle", 4), "rattle differs at byte 4 (zero based)")

    def test_matches_exact_linux_member(self):
        archive = self.tar_archive(["notes/rattle", LINUX, "licenses/text"])
        self.assertEqual(compare_tar(archive, io.BytesIO(b"first\x00last")), (LINUX, None))
        self.assertEqual(compare_tar(archive, io.BytesIO(b"first\x00")), (LINUX, 6))

    def test_matches_xz_linux_member_and_rejects_a_truncated_stream(self):
        archive = self.tar_archive(["notes/rattle", LINUX, "licenses/text"], compression="xz")
        self.assertEqual(compare_tar(archive, io.BytesIO(b"first\x00last")), (LINUX, None))
        self.assertEqual(compare_tar(archive, io.BytesIO(b"first\x00")), (LINUX, 6))

        archive.write_bytes(archive.read_bytes()[:-4])
        with self.assertRaises((EOFError, lzma.LZMAError)):
            compare_tar(archive, io.BytesIO(b"first\x00last"))

    def test_matches_exact_windows_member(self):
        archive = self.zip_archive(["docs/rattle.exe", WINDOWS, "rattle_host.dll"])
        self.assertEqual(compare_zip(archive, io.BytesIO(b"first\x00last")), (WINDOWS, None))
        self.assertEqual(compare_zip(archive, io.BytesIO(b"next")), (WINDOWS, 0))

    def test_a_second_member_that_unpacks_over_the_compiler_is_refused(self):
        folder = LINUX.split("/")[0]
        for second in ("./" + LINUX, folder + "//rattle", folder + "/./rattle", folder + "/Rattle", folder + "/x/../rattle",
                       folder + "\\rattle", LINUX + ".", "/" + LINUX, "RATTLE~1/rattle"):
            with self.subTest(second=second), self.assertRaises(ValueError):
                compare_tar(self.tar_archive([LINUX, second]), io.BytesIO(b"first\x00last"))
        top = WINDOWS.split("/")[0]
        for second in (top + "/Rattle.exe", "./" + WINDOWS, top + "//rattle.exe", WINDOWS + " ", WINDOWS + "::$DATA"):
            with self.subTest(second=second), self.assertRaises(ValueError):
                compare_zip(self.zip_archive([WINDOWS, second]), io.BytesIO(b"first\x00last"))

    def test_links_stay_beside_their_file(self):
        folder = LINUX.split("/")[0]

        def linked(name, to, kind=tarfile.SYMTYPE, then=()):
            archive = self.directory / "release.tar.gz"
            with tarfile.open(archive, "w:gz") as package:
                for member_name in [LINUX]:
                    member = tarfile.TarInfo(member_name)
                    member.size = 4
                    package.addfile(member, io.BytesIO(b"bin\n"))
                member = tarfile.TarInfo(name)
                member.type, member.linkname = kind, to
                package.addfile(member)
                for member_name in then:
                    member = tarfile.TarInfo(member_name)
                    member.size = 1
                    package.addfile(member, io.BytesIO(b"x"))
            return compare_tar(archive, io.BytesIO(b"bin\n"))

        self.assertEqual(linked(folder + "/std/core.rts", "core.rto"), (LINUX, None))
        for name, to, kind, then in ((folder + "/d", "..", tarfile.SYMTYPE, ()), (folder + "/d", "../x", tarfile.SYMTYPE, ()),
                                     (folder, "elsewhere", tarfile.SYMTYPE, ()), (folder + "/x", LINUX, tarfile.LNKTYPE, ()),
                                     (folder + "/d", "std", tarfile.SYMTYPE, (folder + "/d/f",))):
            with self.subTest(name=name, to=to), self.assertRaises(ValueError):
                linked(name, to, kind, then)

    def test_data_after_the_end_of_the_archive_is_refused(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as package:
            member = tarfile.TarInfo(LINUX)
            member.size = 4
            package.addfile(member, io.BytesIO(b"bin\n"))
        archive = self.directory / "release.tar.xz"
        with lzma.open(archive, "wb") as out:
            out.write(raw.getvalue() + b"another archive")
        with self.assertRaisesRegex(ValueError, "after its last member"):
            compare_tar(archive, io.BytesIO(b"bin\n"))

    def test_rejects_missing_or_duplicate_members(self):
        for archive, compare, name in (
            (self.tar_archive, compare_tar, LINUX),
            (self.zip_archive, compare_zip, WINDOWS),
        ):
            for members in (["docs/rattle"], [name, name]):
                with self.subTest(compare=compare, members=members):
                    with self.assertRaises(ValueError):
                        compare(archive(members), io.BytesIO(b"first\x00last"))

    def test_rejects_empty_or_linked_compiler(self):
        with self.assertRaises(ValueError):
            compare_tar(self.tar_archive([LINUX], b""), io.BytesIO(b""))
        with self.assertRaises(ValueError):
            compare_zip(self.zip_archive([WINDOWS], b""), io.BytesIO(b""))

        archive = self.directory / "link.tar.gz"
        with tarfile.open(archive, "w:gz") as package:
            member = tarfile.TarInfo(LINUX)
            member.type = tarfile.SYMTYPE
            member.linkname = "other"
            package.addfile(member)
        with self.assertRaises(ValueError):
            compare_tar(archive, io.BytesIO())

        archive = self.directory / "link.zip"
        with zipfile.ZipFile(archive, "w") as package:
            member = zipfile.ZipInfo(WINDOWS)
            member.create_system = 3
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
            package.writestr(member, b"other")
        with self.assertRaises(ValueError):
            compare_zip(archive, io.BytesIO())
