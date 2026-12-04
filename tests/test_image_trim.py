"""Mistral rejects a request with too many images (HTTP 400, code 3051), and the
cap is per-model: measured 8 for mistral-small/medium/pixtral, 20 for
deepseek-v4-1-flash. The gateway trims the oldest images so a long agent session
degrades instead of dying outright.

The risk with trimming is over-reach: dropping an image that had room, or
mangling a payload that was already fine. These tests pin both directions.
"""
import importlib.util
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_gateway():
    spec = importlib.util.spec_from_file_location("gateway_img_under_test", ROOT / "gateway.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def image_msg(tag="i"):
    return {"role": "user", "content": [
        {"type": "text", "text": tag},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]}


def n_images(messages):
    return sum(
        1
        for m in messages
        if isinstance(m.get("content"), list)
        for p in m["content"]
        if isinstance(p, dict) and p.get("type") == "image_url"
    )


class ImageTrimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load_gateway()

    def test_counts_images_across_messages(self):
        msgs = [image_msg(), {"role": "user", "content": "text"}, image_msg()]
        self.assertEqual(self.gw.count_images(msgs), 2)

    def test_count_ignores_non_list_content(self):
        msgs = [{"role": "user", "content": "plain string"}, {"role": "assistant", "content": None}]
        self.assertEqual(self.gw.count_images(msgs), 0)

    def test_count_handles_garbage_without_raising(self):
        self.assertEqual(self.gw.count_images(None), 0)
        self.assertEqual(self.gw.count_images("nope"), 0)
        self.assertEqual(self.gw.count_images([None, 3, {"content": [None, 7]}]), 0)

    def test_at_limit_is_untouched(self):
        msgs = [image_msg() for _ in range(8)]
        before = json.dumps(msgs)
        self.assertFalse(self.gw.trim_images(msgs, 8))
        self.assertEqual(json.dumps(msgs), before, "payload at the limit must not change")

    def test_under_limit_is_untouched(self):
        msgs = [image_msg() for _ in range(3)]
        before = json.dumps(msgs)
        self.assertFalse(self.gw.trim_images(msgs, 8))
        self.assertEqual(json.dumps(msgs), before)

    def test_over_limit_trims_oldest_first(self):
        msgs = [image_msg(f"img{i}") for i in range(12)]
        self.assertTrue(self.gw.trim_images(msgs, 8))
        self.assertEqual(n_images(msgs), 8)
        # The text label of an old message survives on purpose; only the image
        # part is replaced. So assert on which messages still hold an image.
        with_image = [
            m["content"][0]["text"]
            for m in msgs
            if any(p.get("type") == "image_url" for p in m["content"])
        ]
        self.assertEqual(with_image, [f"img{i}" for i in range(4, 12)])

    def test_trimmed_slot_becomes_text_not_gap(self):
        """The message must keep its shape; an empty content list can itself be invalid."""
        msgs = [image_msg() for _ in range(3)]
        self.gw.trim_images(msgs, 1)
        for m in msgs:
            self.assertTrue(m["content"], "content list went empty")
            for part in m["content"]:
                self.assertIn("type", part)

    def test_marker_mentions_removal(self):
        msgs = [image_msg() for _ in range(3)]
        self.gw.trim_images(msgs, 1)
        text = json.dumps(msgs)
        self.assertIn("gambar lama dihapus", text)

    def test_text_only_conversation_untouched(self):
        msgs = [{"role": "user", "content": "halo"}, {"role": "assistant", "content": "hai"}]
        before = json.dumps(msgs)
        self.assertFalse(self.gw.trim_images(msgs, 8))
        self.assertEqual(json.dumps(msgs), before)

    def test_other_parts_preserved(self):
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "a"},
            {"type": "image_url", "image_url": {"url": "x"}},
            {"type": "text", "text": "b"},
        ]} for _ in range(3)]
        self.gw.trim_images(msgs, 1)
        texts = [p["text"] for m in msgs for p in m["content"] if p.get("type") == "text"]
        self.assertEqual(texts.count("a"), 3)
        self.assertEqual(texts.count("b"), 3)

    def test_limit_comes_from_env(self):
        self.assertIsInstance(self.gw.IMAGE_LIMIT, int)
        self.assertGreater(self.gw.IMAGE_LIMIT, 0)


if __name__ == "__main__":
    unittest.main()
