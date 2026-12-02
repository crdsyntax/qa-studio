"""Pruebas del endurecimiento del servidor local (Host loopback y Content-Type)."""

from __future__ import annotations

import unittest

from studio.server import is_loopback_host


class LoopbackHostTest(unittest.TestCase):
    def test_accepts_loopback_hosts(self) -> None:
        for host in (
            "127.0.0.1",
            "127.0.0.1:8080",
            "localhost",
            "localhost:1234",
            "[::1]",
            "[::1]:9000",
        ):
            self.assertTrue(is_loopback_host(host), host)

    def test_rejects_other_hosts(self) -> None:
        for host in (
            "",
            "evil.example",
            "evil.example:80",
            "127.0.0.1.evil.example",
            "[2001:db8::1]",
            "0.0.0.0",
        ):
            self.assertFalse(is_loopback_host(host), host)


if __name__ == "__main__":
    unittest.main()
