# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0

"""`cargo rattle status | head -1`: a reader that has what it wants ends the command, with no traceback. So do an output
that was closed from the start and one on a full disk, each in its own way.

Run: python3 -m unittest discover -s tests -v
"""

import contextlib
import errno
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

from test_build import Base, cargo_rattle, write
from test_cargo_rattle import SCRIPT


@unittest.skipIf(os.name == "nt", "Windows reports a closed pipe with another error")
class ClosedPipe(Base):
    def end(self, folder, *argv, both=False, **env):
        """The status and the messages of a command whose output nobody reads, or with BOTH its messages neither."""
        read, write_end = os.pipe()
        os.close(read)
        try:
            done = subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=folder, stdout=write_end,
                                  stderr=write_end if both else subprocess.PIPE, text=True, env=dict(os.environ, **env))
        finally:
            os.close(write_end)
        return done.returncode, done.stderr

    def shell(self, folder, script, *argv):
        done = subprocess.run(["/bin/sh", "-c", script, sys.executable, str(SCRIPT), *argv], cwd=folder,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return done.returncode, done.stdout, done.stderr

    def in_a_pipe(self, how):
        """`tree` that prints a line which nobody reads and then raises HOW, or that is HOW: what main() ends with."""
        def tree(args):
            print("app v0.1.0")
            raise how

        read, write_end = os.pipe()
        os.close(read)
        out, err = open(write_end, "w", encoding="utf-8"), io.StringIO()
        self.addCleanup(out.close)
        with mock.patch.object(cargo_rattle, "cmd_tree", side_effect=how if callable(how) else tree), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), mock.patch.object(sys, "argv", ["cargo-rattle", "tree"]):
            with self.assertRaises(SystemExit) as end:
                cargo_rattle.main()
        out.close()  # as Python does at its end: nothing is left that could fail
        return end.exception.code, err.getvalue()

    def test_a_long_and_a_short_output_end_without_a_traceback(self):
        folder = self.project()
        for argv in (("tree",), ("--help",), ("status", "--help"), ("--version",)):  # these fail only when Python flushes
            with self.subTest(argv=argv):
                self.assertEqual(self.end(folder, *argv), (141, ""))
        write(folder / "src/main.rt", "fn main() {}\n" + "".join("fn f%d() {}\n" % i for i in range(4000)))
        self.assertEqual(self.end(folder, "status"), (141, ""))
        self.assertEqual(self.end(folder, "status", PYTHONUNBUFFERED="1"), (141, ""))
        self.assertEqual(self.end(folder, "status", both=True)[0], 141)

    def test_a_command_that_fails_keeps_its_status(self):
        for argv, status in ((("build",), 1), (("nosuch",), 2), (("build", "--nosuch"), 2)):
            with self.subTest(argv=argv):
                self.assertEqual(self.end(self.work, *argv, both=True)[0], status)
                self.assertNotIn("Traceback", self.end(self.work, *argv)[1])
        self.assertEqual(self.in_a_pipe(SystemExit(101)), (101, ""))
        code, err = self.in_a_pipe(PermissionError(errno.EACCES, "Permission denied", "other/Rattle.json"))
        self.assertEqual(code, 1)
        self.assertIn("cannot write ", err)  # the words of explain_os_error

    def test_what_goes_past_the_screen_counts_too(self):
        """The bytes of `fmt --stdin`, and the text of `watch` and of a program's own output."""
        def text(args):
            print("x" * size, file=cargo_rattle._unfiltered(sys.stdout))

        def data(args):
            sys.stdout.buffer.write(b"x" * size)
            sys.stdout.buffer.flush()

        for size in (1, 200000):  # the second is more than a buffer holds
            for how in (text, data):
                with self.subTest(size=size, how=how.__name__):
                    self.assertEqual(self.in_a_pipe(how), (141, ""))

    def test_ctrl_c_while_the_last_of_the_output_waits_for_its_reader(self):
        """As in `| less`: what is left is dropped, or Python would wait for that reader again as it ends."""
        with mock.patch.object(cargo_rattle, "_output_error", side_effect=KeyboardInterrupt):
            try:
                self.assertEqual(self.in_a_pipe(lambda args: print("app v0.1.0")), (130, "\ninterrupted\n"))
            except KeyboardInterrupt:  # which would end the whole run of the tests
                self.fail("main() let it through")

    def test_an_output_that_was_closed_from_the_start_is_no_failure(self):
        self.assertEqual(self.shell(self.work, 'exec "$0" "$@" >&-', "new", "app")[0], 0)
        self.assertTrue((self.work / "app/Rattle.json").is_file())
        for argv in (("tree",), ("--help",), ("status",)):
            with self.subTest(argv=argv):
                self.assertEqual(self.shell(self.work / "app", 'exec "$0" "$@" >&-', *argv), (0, "", ""))
        code, out, _ = self.shell(self.work / "app", 'exec "$0" "$@" 2>&-', "tree")
        self.assertEqual((code, out.split()[:1]), (0, ["app"]))
        code, _, err = self.shell(self.work, 'exec "$0" "$@" >&-', "build")
        self.assertEqual((code, err.startswith("cargo rattle: could not find")), (1, True))

    def test_an_output_that_a_disk_does_not_take_is_said_in_one_line(self):
        folder = self.project()
        long = write(self.work / "long/src/main.rt", "fn main() {}\n" + "".join("fn f%d() {}\n" % i for i in range(4000)))
        write(self.work / "long/Rattle.json", (folder / "Rattle.json").read_text(encoding="utf-8"))
        for where, command in ((folder, "tree"), (long.parents[1], "status")):  # at the flush, and in the command
            with self.subTest(command=command):
                self.assertEqual(self.shell(where, 'ulimit -f 0; exec "$0" "$@" >out.txt', command),
                                 (1, "", "cargo rattle: cannot write the output: %s\n" % os.strerror(errno.EFBIG)))

    def test_the_broken_pipe_of_a_connection_or_a_program_is_not_hidden(self):
        with mock.patch.object(cargo_rattle, "cmd_tree", side_effect=BrokenPipeError(errno.EPIPE, "Broken pipe")):
            with self.assertRaises(BrokenPipeError):
                self.run_in(self.project(), "tree")
        # Nor if the output has failed too, with the same number: the two are told apart by where they come from.
        with self.assertRaisesRegex(BrokenPipeError, "of a program"):
            self.in_a_pipe(BrokenPipeError(errno.EPIPE, "of a program"))


if __name__ == "__main__":
    unittest.main()
