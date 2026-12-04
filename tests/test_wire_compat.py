"""Wire-level behaviour that a native provider has and this gateway lacked.

These are the things a client notices without being told: whether the response is
framed with chunked encoding, whether the final usage chunk has a choice in it,
whether a browser can call the API at all, whether an error message reads like a
sentence or like a JSON document. Each test pins one of those, plus the bound that
keeps a runaway caller from allocating without limit.
"""
import importlib.util
import json
import os
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_gateway():
    spec = importlib.util.spec_from_file_location("gateway_wire_under_test", ROOT / "gateway.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ChunkFramingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_chunk_framing_is_hex_length_then_crlf(self):
        framed = self.gw.sse_chunk(b"data: hi\n\n")
        self.assertEqual(framed, b"a\r\ndata: hi\n\n\r\n")
        self.assertTrue(framed.startswith(b"a\r\n"), "length must be hex, not decimal")
        self.assertTrue(framed.endswith(b"\r\n"))

    def test_empty_payload_still_frames(self):
        self.assertEqual(self.gw.sse_chunk(b""), b"0\r\n\r\n")

    def test_terminator_is_zero_length_chunk(self):
        """The stream ends with a null chunk, not by closing the socket."""
        self.assertEqual(b"0\r\n\r\n", self.gw.sse_chunk(b""))


class UsageChunkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def _run(self, payload: dict) -> dict:
        event = b"data: " + json.dumps(payload).encode() + b"\n\n"
        out = self.gw.finalize_usage_chunk(event)
        return json.loads(out[6:].split(b"\n\n")[0])

    def test_usage_only_chunk_gains_a_placeholder_choice(self):
        """OpenAI sends one empty-delta choice with the totals; Mistral sends none."""
        got = self._run({"usage": {"prompt_tokens": 5, "completion_tokens": 2}, "choices": []})
        self.assertEqual(len(got["choices"]), 1)
        self.assertEqual(got["choices"][0]["delta"], {})
        self.assertEqual(got["usage"]["completion_tokens"], 2)

    def test_chunk_with_content_is_untouched(self):
        payload = {"choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": None}],
                   "usage": {"prompt_tokens": 1}}
        self.assertEqual(self._run(payload), payload)

    def test_chunk_without_usage_is_untouched(self):
        payload = {"choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": None}]}
        self.assertEqual(self._run(payload), payload)

    def test_done_sentinel_untouched(self):
        event = b"data: [DONE]\n\n"
        self.assertEqual(self.gw.finalize_usage_chunk(event), event)

    def test_non_data_line_untouched(self):
        event = b"event: response.created\ndata: {}\n\n"
        self.assertEqual(self.gw.finalize_usage_chunk(event), event)

    def test_malformed_json_untouched(self):
        event = b"data: {not json\n\n"
        self.assertEqual(self.gw.finalize_usage_chunk(event), event)


class ErrorMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_unwraps_nested_error_object(self):
        """A client printing error.message must not get a JSON document."""
        detail = json.dumps({
            "object": "error",
            "message": "Total number of images exceeds the maximum allowed of 8.",
            "code": "3051",
        }).encode()
        message = self.gw.upstream_error_message(400, detail)
        self.assertEqual(message, "Total number of images exceeds the maximum allowed of 8.")
        self.assertNotIn("{", message)

    def test_unwraps_error_inside_error_key(self):
        detail = json.dumps({"error": {"message": "Invalid model: x"}}).encode()
        self.assertEqual(self.gw.upstream_error_message(404, detail), "Invalid model: x")

    def test_plain_text_passes_through(self):
        self.assertEqual(self.gw.upstream_error_message(500, b"boom"), "boom")

    def test_empty_body_falls_back_to_code(self):
        self.assertEqual(self.gw.upstream_error_message(502, b""), "HTTP 502")

    def test_unknown_model_is_named_in_the_message(self):
        detail = json.dumps({"object": "error", "message": "Invalid model: nope"}).encode()
        got = self.gw.upstream_error_message(404, detail, "nope")
        self.assertIn("nope", got)
        self.assertIn("tidak tersedia", got)


class CorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_loopback_origin_allowed(self):
        for origin in ("http://localhost:3000", "http://127.0.0.1:5173", "http://[::1]:8080"):
            self.assertTrue(self.gw.loopback_origin(origin), origin)
            self.assertIn("Access-Control-Allow-Origin", self.gw.cors_headers(origin))

    def test_foreign_origin_denied(self):
        """A wildcard would let any open page spend the user's quota."""
        self.assertEqual(self.gw.cors_headers("https://evil.example"), {})
        self.assertFalse(self.gw.loopback_origin("https://evil.example"))

    def test_missing_origin_is_not_an_error(self):
        self.assertEqual(self.gw.cors_headers(None), {})

    def test_allow_origin_echoes_the_caller(self):
        headers = self.gw.cors_headers("http://localhost:3000")
        self.assertEqual(headers["Access-Control-Allow-Origin"], "http://localhost:3000")
        self.assertIn("Authorization", headers["Access-Control-Allow-Headers"])

    def test_explicit_allow_list_is_honoured(self):
        original = self.gw.CORS_ORIGINS
        try:
            setattr(self.gw, "CORS_ORIGINS", ("https://app.example",))
            self.assertIn("Access-Control-Allow-Origin", self.gw.cors_headers("https://app.example"))
            self.assertEqual(self.gw.cors_headers("https://other.example"), {})
        finally:
            setattr(self.gw, "CORS_ORIGINS", original)


class BodyLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_limit_is_defined_and_generous_enough_for_images(self):
        self.assertIsInstance(self.gw.MAX_BODY_BYTES, int)
        self.assertGreater(self.gw.MAX_BODY_BYTES, 8 * 1024 * 1024)

    def test_limit_is_overridable_by_env(self):
        spec = importlib.util.spec_from_file_location("gw_limit_env", ROOT / "gateway.py")
        if spec is None or spec.loader is None:
            self.skipTest("cannot load gateway.py")
        module = importlib.util.module_from_spec(spec)
        old = os.environ.get("MAX_BODY_BYTES")
        os.environ["MAX_BODY_BYTES"] = "1234"
        try:
            spec.loader.exec_module(module)
            self.assertEqual(module.MAX_BODY_BYTES, 1234)
        finally:
            if old is None:
                os.environ.pop("MAX_BODY_BYTES", None)
            else:
                os.environ["MAX_BODY_BYTES"] = old


if __name__ == "__main__":
    unittest.main()
