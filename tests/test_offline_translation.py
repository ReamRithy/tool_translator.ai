"""Local inference must preserve row boundaries and never publish truncated text."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from modules import offline_translation as ot


class OfflineTranslationTests(unittest.TestCase):
    def engine(self):
        engine = ot.OfflineTranslator.__new__(ot.OfflineTranslator)
        engine.languages = {"zho_Hans", "zho_Hant", "eng_Latn", "khm_Khmr"}
        engine.tokenizer = Mock()
        engine.tokenizer.encode.side_effect = lambda text, **kwargs: text.split()
        engine.tokenizer.decode.side_effect = lambda tokens: " ".join(tokens)
        engine.model = Mock()
        engine.model.translate_batch.side_effect = lambda rows, **kwargs: [
            SimpleNamespace(hypotheses=[["khm_Khmr", f"ខ្មែរ{index}"]]) for index in range(len(rows))]
        return engine

    def test_multiline_blank_paragraphs_and_rows_stay_aligned(self):
        engine = self.engine()
        self.assertEqual(engine.translate_batch(["one two\n\nthree", "four"], "zh-CN"),
                         ["ខ្មែរ0\n\nខ្មែរ1", "ខ្មែរ2"])
        sources = engine.model.translate_batch.call_args.args[0]
        self.assertEqual(sources, [["zho_Hans", "one", "two", "</s>"],
                                   ["zho_Hans", "three", "</s>"], ["zho_Hans", "four", "</s>"]])

    def test_long_input_is_split_by_tokens_and_every_token_is_sent(self):
        engine = self.engine()
        tokens = [f"token{index}" for index in range(700)]
        result = engine.translate_batch([" ".join(tokens)], "en")
        sources = engine.model.translate_batch.call_args.args[0]
        self.assertTrue(all(len(row) <= ot._MAX_SOURCE_TOKENS + 2 for row in sources))
        self.assertEqual([token for row in sources for token in row[1:-1]], tokens)
        self.assertEqual(result, ["ខ្មែរ0 ខ្មែរ1 ខ្មែរ2"])

    def test_truncated_translation_does_not_publish_partial_paragraph(self):
        engine = self.engine()
        engine.model.translate_batch.side_effect = None
        engine.model.translate_batch.return_value = [
            SimpleNamespace(hypotheses=[["khm_Khmr", "ខ្មែរ"]]),
            SimpleNamespace(hypotheses=[["khm_Khmr"] + ["ខ្មែរ"] * (ot._MAX_TARGET_TOKENS - 1)]),
            SimpleNamespace(hypotheses=[["khm_Khmr", "បន្ទាប់"]]),
        ]
        self.assertEqual(engine.translate_batch(["one\ntwo", "three"], "en"), ["", "បន្ទាប់"])

    def test_missing_result_does_not_shift_next_row(self):
        engine = self.engine()
        engine.model.translate_batch.side_effect = None
        engine.model.translate_batch.return_value = [SimpleNamespace(hypotheses=[]),
                                                    SimpleNamespace(hypotheses=[["khm_Khmr", "ខ្មែរ"]])]

        self.assertEqual(engine.translate_batch(["one", "two"], "en"), ["", "ខ្មែរ"])

    def test_inconclusive_source_language_is_rejected_before_inference(self):
        engine = self.engine()
        with self.assertRaises(ot.OfflineTranslationError):
            engine.translate_batch(["one"], "auto")
        engine.model.translate_batch.assert_not_called()

    def test_model_is_loaded_only_once_for_subsequent_batches(self):
        engine = self.engine()
        with patch.object(ot, "_ENGINE", None), patch.object(ot, "OfflineTranslator", return_value=engine) as load:
            self.assertEqual(ot.translate_batch(["one"], "en"), ["ខ្មែរ0"])
            self.assertEqual(ot.translate_batch(["two"], "en"), ["ខ្មែរ0"])
        load.assert_called_once()

    def test_download_is_pinned_verified_and_reused_without_network(self):
        data = b"test model data"
        with TemporaryDirectory() as folder, patch.object(ot, "MODEL_DIR", Path(folder)), \
                patch.object(ot, "MODEL_FILES", ("model.bin",)), \
                patch.object(ot, "MODEL_HASHES", {"model.bin": hashlib.sha256(data).hexdigest()}), \
                patch("huggingface_hub.hf_hub_download") as download:
            download.side_effect = lambda *args, **kwargs: (Path(folder) / "model.bin").write_bytes(data)
            ot._ensure_model(Mock())
            ot._ensure_model(Mock())
            download.assert_called_once_with(ot.MODEL_REPO, "model.bin", revision=ot.MODEL_REVISION,
                                              local_dir=folder, token=False, force_download=False)

    def test_corrupt_download_is_not_loaded(self):
        with TemporaryDirectory() as folder, patch.object(ot, "MODEL_DIR", Path(folder)), \
                patch.object(ot, "MODEL_FILES", ("model.bin",)), \
                patch.object(ot, "MODEL_HASHES", {"model.bin": "wrong hash"}), \
                patch("huggingface_hub.hf_hub_download") as download:
            download.side_effect = lambda *args, **kwargs: (Path(folder) / "model.bin").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ot.OfflineTranslationError, "integrity check"):
                ot._ensure_model(Mock())


if __name__ == "__main__":
    unittest.main()
