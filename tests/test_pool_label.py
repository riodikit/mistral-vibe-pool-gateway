"""The pool label must reflect what the gateway actually sent to Mistral, not a
guess from the key name. `metadata.call_source` is the field that moves a request
between the $150 Vibe budget and the $15 API budget — verified by A/B probe — so
pool_for() reads that same field back out of the payload.

A wrong answer here is expensive: it would tell the reader spend is landing on
the $150 budget while it quietly drains the $15 one.
"""
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_gateway():
    spec = importlib.util.spec_from_file_location("gateway_pool_under_test", ROOT / "gateway.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PoolForTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_attributed_request_is_vibe(self):
        req = {"model": "m", "metadata": {"call_source": "vibe_code"}}
        self.assertEqual(self.gw.pool_for(req), ("vibe", True))

    def test_no_metadata_is_api(self):
        self.assertEqual(self.gw.pool_for({"model": "m"}), ("api", False))

    def test_empty_metadata_is_api(self):
        self.assertEqual(self.gw.pool_for({"metadata": {}}), ("api", False))

    def test_other_call_source_is_api_unattributed(self):
        req = {"metadata": {"call_source": "something_else"}}
        self.assertEqual(self.gw.pool_for(req), ("api", False))

    def test_metadata_not_a_dict_is_api(self):
        """A client can send metadata as a string; it must not raise."""
        self.assertEqual(self.gw.pool_for({"metadata": "nope"}), ("api", False))
        self.assertEqual(self.gw.pool_for({"metadata": None}), ("api", False))

    def test_after_attribution_pool_is_vibe(self):
        """The real sequence: attribute first, then label. Must agree."""
        req = {"model": "m", "messages": []}
        self.gw.apply_attribution(req)
        self.assertEqual(self.gw.pool_for(req), ("vibe", True))

    def test_entry_records_pool(self):
        entry = self.gw.request_open(
            "POST", "/v1/chat/completions", "m", False, "curl", "vibe", True)
        self.assertEqual(entry["pool"], "vibe")
        self.assertTrue(entry["attributed"])

    def test_entry_defaults_to_api(self):
        entry = self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl")
        self.assertEqual(entry["pool"], "api")
        self.assertFalse(entry["attributed"])

    def test_by_pool_split_counts_separately(self):
        """The two budgets must never be summed into one number."""
        with self.gw.REQUEST_FEED_LOCK:
            self.gw.REQUEST_FEED.clear()
        self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl", "vibe", True)
        self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl", "vibe", True)
        self.gw.request_open("POST", "/v1/chat/completions", "m", False, "curl", "api", False)

        by_pool = {}
        for e in list(self.gw.REQUEST_FEED):
            by_pool.setdefault(e["pool"], 0)
            by_pool[e["pool"]] += 1
        self.assertEqual(by_pool, {"vibe": 2, "api": 1})


if __name__ == "__main__":
    unittest.main()
