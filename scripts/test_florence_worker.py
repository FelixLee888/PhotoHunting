import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts.florence_worker import (
    DEFAULT_QWEN_MODEL_ID,
    QwenMlxAnalyzer,
    PhotoHuntingApiClient,
    build_worker_id,
    derive_analysis_version,
    parse_args,
)


class LocalSourceMapTests(unittest.TestCase):
    def test_reads_mapped_photo_without_api_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            photo = root / "trip" / "photo.jpg"
            photo.parent.mkdir()
            Image.new("RGB", (2, 3), "red").save(photo)
            client = PhotoHuntingApiClient(
                api_base_url="http://localhost:8000/api",
                worker_id="test",
                analysis_model="test",
                analysis_version="test",
                timeout_seconds=1,
                request_retries=1,
                retry_delay_seconds=0,
                source_path_maps=[f"/share/photos={root}"],
            )
            try:
                client._request = lambda *_args, **_kwargs: self.fail("unexpected network request")
                image = client.fetch_image("http://localhost/stream", "/share/photos/trip/photo.jpg")
                self.assertEqual(image.size, (2, 3))
                image.close()
                self.assertIsNone(client.mapped_source_path("/share/other/photo.jpg"))
            finally:
                client.close()


class Qwen4WorkerDefaultsTests(unittest.TestCase):
    def test_default_engine_is_qwen4_mlx(self):
        with mock.patch.object(sys, "argv", ["florence_worker.py"]):
            args = parse_args()
        self.assertEqual(args.engine, "qwen-mlx")
        self.assertEqual(DEFAULT_QWEN_MODEL_ID, "mlx-community/Qwen4-35B-A3B-oQ4e-mtp")
        self.assertEqual(args.qwen_draft_model, None)
        self.assertTrue(build_worker_id("qwen-mlx").endswith("-qwen4-mlx"))

    def test_qwen_draft_model_argument(self):
        with mock.patch.object(
            sys,
            "argv",
            ["florence_worker.py", "--qwen-draft-model", "/models/qwen4-dflash2"],
        ):
            args = parse_args()
        self.assertEqual(args.qwen_draft_model, "/models/qwen4-dflash2")

    def test_florence_engine_still_selectable(self):
        with mock.patch.object(
            sys,
            "argv",
            ["florence_worker.py", "--engine", "florence", "--model-id", "microsoft/Florence-2-base-ft"],
        ):
            args = parse_args()
        self.assertEqual(args.engine, "florence")
        self.assertEqual(args.model_id, "microsoft/Florence-2-base-ft")

    def test_qwen4_analysis_version(self):
        self.assertEqual(
            derive_analysis_version(DEFAULT_QWEN_MODEL_ID, "balanced"),
            "qwen4-35b-a3b-oq4e-mtp-balanced-landmarks-v2",
        )

    def test_ask_passes_vision_cache_and_speculative_drafter(self):
        seen = {}

        def generate(*args, **kwargs):
            seen.update(kwargs)
            return type("Result", (), {"text": "ok"})()

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.model = object()
        analyzer.processor = object()
        analyzer.generate = generate
        analyzer._format_prompt = lambda question: question
        analyzer.vision_cache = object()
        analyzer.draft_model = object()
        analyzer.draft_kind = "mtp"
        self.assertEqual(analyzer._ask("Describe.", Path("image.jpg"), max_tokens=32), "ok")
        self.assertIs(seen["vision_cache"], analyzer.vision_cache)
        self.assertIs(seen["draft_model"], analyzer.draft_model)
        self.assertEqual(seen["draft_kind"], "mtp")

    def test_format_prompt_renders_qwen4_messages_with_processor_template(self):
        seen = {}

        class FakeProcessor:
            def apply_chat_template(self, messages, **kwargs):
                seen["messages"] = messages
                seen["processor_kwargs"] = kwargs
                return "formatted"

        def apply_chat_template(processor, config, question, **kwargs):
            seen["helper_kwargs"] = kwargs
            return [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": question}]}]

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.processor = FakeProcessor()
        analyzer.config = {}
        analyzer.apply_chat_template = apply_chat_template
        self.assertEqual(analyzer._format_prompt("Describe the image."), "formatted")
        self.assertEqual(
            seen["helper_kwargs"],
            {"num_images": 1, "enable_thinking": False, "return_messages": True},
        )
        self.assertEqual(seen["messages"][0]["role"], "user")
        self.assertEqual(
            seen["processor_kwargs"],
            {"tokenize": False, "add_generation_prompt": True, "enable_thinking": False},
        )

    def test_format_prompt_prefers_tokenizer_renderer_when_processor_has_no_template(self):
        # Qwen4 oQ4e-mtp exposes a Python renderer on the tokenizer while the
        # processor has no chat template; the processor call must not be used.
        seen = {}

        class FakeTokenizer:
            def apply_chat_template(self, messages, **kwargs):
                seen["tokenizer_messages"] = messages
                seen["tokenizer_kwargs"] = kwargs
                return "tokenizer-formatted"

        class FakeProcessor:
            tokenizer = FakeTokenizer()

            def apply_chat_template(self, messages, **kwargs):
                raise ValueError("Cannot use apply_chat_template because this processor does not have a chat template.")

        def apply_chat_template(processor, config, question, **kwargs):
            return [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": question}]}]

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.processor = FakeProcessor()
        analyzer.config = {}
        analyzer.apply_chat_template = apply_chat_template
        self.assertEqual(analyzer._format_prompt("Describe the image."), "tokenizer-formatted")
        self.assertEqual(seen["tokenizer_messages"][0]["role"], "user")
        self.assertEqual(
            seen["tokenizer_kwargs"],
            {"tokenize": False, "add_generation_prompt": True, "enable_thinking": False},
        )

    def test_format_prompt_tokenizer_retries_without_thinking_flag(self):
        calls = []

        class FakeTokenizer:
            def apply_chat_template(self, messages, **kwargs):
                calls.append(kwargs)
                if "enable_thinking" in kwargs:
                    raise TypeError("unexpected keyword argument 'enable_thinking'")
                return "tokenizer-defaults"

        class FakeProcessor:
            tokenizer = FakeTokenizer()

        def apply_chat_template(processor, config, question, **kwargs):
            return [{"role": "user", "content": question}]

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.processor = FakeProcessor()
        analyzer.config = {}
        analyzer.apply_chat_template = apply_chat_template
        self.assertEqual(analyzer._format_prompt("Describe the image."), "tokenizer-defaults")
        self.assertEqual(
            calls,
            [
                {"tokenize": False, "add_generation_prompt": True, "enable_thinking": False},
                {"tokenize": False, "add_generation_prompt": True},
            ],
        )

    def test_format_prompt_falls_back_when_processor_template_rejects_messages(self):
        calls = []

        class FakeProcessor:
            def apply_chat_template(self, messages, **kwargs):
                raise ValueError("unexpected message format")

        def apply_chat_template(processor, config, question, **kwargs):
            calls.append(kwargs)
            if "return_messages" in kwargs:
                return [{"role": "user", "content": question}]
            return "formatted-fallback"

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.processor = FakeProcessor()
        analyzer.config = {}
        analyzer.apply_chat_template = apply_chat_template
        self.assertEqual(analyzer._format_prompt("Describe the image."), "formatted-fallback")
        self.assertEqual(calls[-1], {"num_images": 1, "enable_thinking": False})

    def test_format_prompt_falls_back_when_template_rejects_thinking_flag(self):
        calls = []

        class FakeProcessor:
            def apply_chat_template(self, messages, **kwargs):
                raise TypeError("unexpected keyword argument")

        def apply_chat_template(processor, config, question, **kwargs):
            calls.append(kwargs)
            if "enable_thinking" in kwargs:
                raise TypeError("unexpected keyword argument")
            return "default-template"

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.processor = FakeProcessor()
        analyzer.config = {}
        analyzer.apply_chat_template = apply_chat_template
        self.assertEqual(analyzer._format_prompt("Describe the image."), "default-template")
        self.assertEqual(calls, [{"num_images": 1, "enable_thinking": False, "return_messages": True}, {"num_images": 1, "enable_thinking": False}, {"num_images": 1}])

    def test_qwen_response_removes_thinking_marker_and_preamble(self):
        self.assertEqual(QwenMlxAnalyzer._clean_response("A fish swims."), "A fish swims.")
        self.assertEqual(QwenMlxAnalyzer._clean_response("</think> A fish swims."), "A fish swims.")
        self.assertEqual(
            QwenMlxAnalyzer._clean_response("<think>Let me inspect it.</think>\nA fish swims."),
            "A fish swims.",
        )
        self.assertEqual(
            QwenMlxAnalyzer._clean_response("Thinking Process: inspect it.</think> A fish swims."),
            "A fish swims.",
        )
        self.assertIsNone(QwenMlxAnalyzer._clean_response("Thinking Process.</think>"))


if __name__ == "__main__":
    unittest.main()
