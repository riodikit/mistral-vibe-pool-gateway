#!/usr/bin/env python3
"""Tests for the gateway's request-shaping, which decides where a request bills.

Run: python3 -m unittest discover -s tests -v   (from ~/mistral-gateway)
"""
import pathlib
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import gateway  # noqa: E402


class TestAttribution(unittest.TestCase):
    def test_adds_call_source_marker(self):
        request = {"model": "m", "messages": []}
        self.assertTrue(gateway.apply_attribution(request))
        self.assertEqual(request["metadata"]["call_source"], "vibe_code")
        self.assertEqual(request["metadata"]["client_version"], gateway.CLIENT_VERSION)

    def test_idempotent(self):
        request = {"model": "m", "messages": []}
        gateway.apply_attribution(request)
        self.assertFalse(gateway.apply_attribution(request))

    def test_client_metadata_is_kept(self):
        request = {"metadata": {"trace": "abc", "call_source": "vibe_code"}}
        gateway.apply_attribution(request)
        self.assertEqual(request["metadata"]["trace"], "abc")
        self.assertEqual(request["metadata"]["call_source"], "vibe_code")

    def test_non_dict_metadata_is_replaced(self):
        request = {"metadata": "oops"}
        gateway.apply_attribution(request)
        self.assertIsInstance(request["metadata"], dict)
        self.assertEqual(request["metadata"]["call_source"], "vibe_code")

    def test_disabled_header_leaves_request_alone(self):
        request = {"model": "m"}
        with mock.patch.dict(os.environ, {"VIBE_ATTRIBUTION": "0"}):
            self.assertFalse(gateway.apply_attribution(request))
        self.assertNotIn("metadata", request)

    def test_attribution_re_enabled_after_env_change(self):
        """The toggle must take effect after config load, not only at import time."""
        with mock.patch.dict(os.environ, {"VIBE_ATTRIBUTION": "1"}):
            self.assertTrue(gateway.attribution_enabled())
        with mock.patch.dict(os.environ, {"VIBE_ATTRIBUTION": "off"}):
            self.assertFalse(gateway.attribution_enabled())


if __name__ == "__main__":
    unittest.main()
