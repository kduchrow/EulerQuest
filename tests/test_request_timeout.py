"""Tests for the socket timeout on the HTTP handler."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import server  # noqa: E402


class RequestTimeoutTests(unittest.TestCase):
    def test_handler_has_socket_timeout(self):
        self.assertIsNotNone(getattr(server.Handler, "timeout", None))
        self.assertGreater(server.Handler.timeout, 0)
        self.assertLessEqual(server.Handler.timeout, 60)
