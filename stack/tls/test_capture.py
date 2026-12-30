#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What `capture.py` asks of the other end of its sockets: a record in time, from the program it
started. Uses only its own sockets; no `openssl`, no `curl`."""
import os
import socket
import subprocess
import sys
import threading
import time
import unittest

import capture


def pair():
    server, port = capture.listener()
    other = socket.create_connection(("127.0.0.1", port), timeout=15)
    ours, _ = server.accept()
    server.close()
    return ours, other


class Capture(unittest.TestCase):
    def test_a_record_that_trickles_in_ends_at_its_deadline(self):
        ours, other = pair()
        stop = threading.Event()

        def trickle():
            other.sendall(b"\x16\x03\x03\x01\x00")
            while not stop.wait(0.05):
                other.sendall(b"x")

        sender = threading.Thread(target=trickle, daemon=True)
        sender.start()
        started = time.monotonic()
        try:
            with self.assertRaisesRegex((RuntimeError, socket.timeout), "in time|timed out"):
                capture.read_record(ours, started + 0.5)
            self.assertLess(time.monotonic() - started, 5)
        finally:
            stop.set()
            sender.join()
            ours.close()
            other.close()

    @unittest.skipUnless(os.path.exists("/proc/net/tcp"), "needs /proc")
    def test_only_the_program_that_holds_the_other_end_is_taken(self):
        ours, other = pair()
        stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertFalse(capture.held_by(stranger, ours))
            with self.assertRaisesRegex(RuntimeError, "not the program"):
                capture.require_peer(stranger, ours)
        finally:
            stranger.kill()
            stranger.wait()
            other.close()

    @unittest.skipUnless(os.path.exists("/proc/net/tcp"), "needs /proc")
    def test_the_program_that_was_started_is_taken(self):
        server, port = capture.listener()
        code = "import socket, time; s = socket.create_connection(('127.0.0.1', %d)); time.sleep(60)" % port
        child = subprocess.Popen([sys.executable, "-c", code])
        try:
            conn, _ = server.accept()
            capture.require_peer(child, conn)
            conn.close()
        finally:
            child.kill()
            child.wait()
            server.close()


if __name__ == "__main__":
    unittest.main()
