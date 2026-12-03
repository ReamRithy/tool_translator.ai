"""Local NLLB translation for non-commercial use; source text stays on device."""

import hashlib
from importlib.util import find_spec
import os
from pathlib import Path
from threading import RLock


MODEL_REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
MODEL_REVISION = "302d78f00e6fdb50a1064059df7c392b735e9d05"
MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "nllb-600M-int8"
MODEL_FILES = ("config.json", "shared_vocabulary.txt", "sentencepiece.bpe.model", "model.bin")
MODEL_HASHES = {
    "model.bin": "ed1beaf75134de7505315a5223162f56acff397eff6b50638a500d3936fe707b",
    "sentencepiece.bpe.model": "14bb8dfb35c0ffdea7bc01e56cea38b9e3d5efcdcb9c251d6b40538e1aab555a",
}
_LANGUAGES = {
    "en": "eng_Latn", "zh": "zho_Hans", "zh-cn": "zho_Hans", "zh-tw": "zho_Hant",
    "ja": "jpn_Jpan", "ko": "kor_Hang", "th": "tha_Thai", "vi": "vie_Latn",
    "fr": "fra_Latn", "de": "deu_Latn", "es": "spa_Latn", "ru": "rus_Cyrl",
    "ar": "arb_Arab", "km": "khm_Khmr",
}
_TARGET_TOKEN = "khm_Khmr"
_MAX_SOURCE_TOKENS = 256
_MAX_TARGET_TOKENS = 512
_LOCK = RLock()
_ENGINE = None


class OfflineTranslationError(RuntimeError):
    pass


def is_available():
    return all(find_spec(name) is not None for name in ("ctranslate2", "sentencepiece", "huggingface_hub"))


def _matches_hash(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == expected


def _ensure_model(progress_cb):
    from huggingface_hub import hf_hub_download

    for index, name in enumerate(MODEL_FILES, 1):
        path = MODEL_DIR / name
        expected = MODEL_HASHES.get(name)
        valid = path.is_file() and path.stat().st_size > 0
        if valid and expected:
            valid = _matches_hash(path, expected)
        if valid:
            continue
        progress_cb(f"Downloading offline translation model (~630 MB, once): {name} ({index}/{len(MODEL_FILES)})…")
        hf_hub_download(MODEL_REPO, name, revision=MODEL_REVISION,
                        local_dir=str(MODEL_DIR), token=False, force_download=path.exists())
        if expected and not _matches_hash(path, expected):
            raise OfflineTranslationError("Offline translation model download failed its integrity check. Please retry.")


class OfflineTranslator:
    def __init__(self, progress_cb):
        try:
            import ctranslate2
            import sentencepiece

            _ensure_model(progress_cb)
            progress_cb("Loading offline NLLB translator on CPU…")
            self.tokenizer = sentencepiece.SentencePieceProcessor(
                model_file=str(MODEL_DIR / "sentencepiece.bpe.model"))
            self.languages = set((MODEL_DIR / "shared_vocabulary.txt").read_text(encoding="utf-8").splitlines())
            self.model = ctranslate2.Translator(str(MODEL_DIR), device="cpu", compute_type="int8",
                                               inter_threads=1, intra_threads=min(4, os.cpu_count() or 1))
        except OfflineTranslationError:
            raise
        except ImportError as exc:
            raise OfflineTranslationError("Offline translation needs sentencepiece, ctranslate2 and huggingface-hub. Install requirements.txt and restart.") from exc
        except Exception as exc:
            # Hub errors can include URLs and local credentials; keep UI errors generic.
            raise OfflineTranslationError("Could not download or load the offline translation model. Check your connection and free disk space, then retry.") from exc

    def translate_batch(self, texts, source_lang):
        language_token = _LANGUAGES.get(source_lang.lower(), source_lang)
        if language_token not in self.languages:
            raise OfflineTranslationError("Choose a supported source language for offline translation; automatic detection was inconclusive.")

        # Keep row and paragraph boundaries explicitly. Split by tokens so long
        # Chinese lines cannot be silently truncated by an encoder input limit.
        encoded, rows = [], []
        for text in texts:
            paragraphs = []
            for paragraph in text.split("\n"):
                tokens = self.tokenizer.encode(paragraph, out_type=str)
                start = len(encoded)
                for offset in range(0, len(tokens), _MAX_SOURCE_TOKENS):
                    encoded.append([language_token] + tokens[offset:offset + _MAX_SOURCE_TOKENS] + ["</s>"])
                paragraphs.append((start, len(encoded)))
            rows.append(paragraphs)

        outputs = self.model.translate_batch(
            encoded, target_prefix=[[_TARGET_TOKEN] for _ in encoded],
            beam_size=4, max_batch_size=8, max_input_length=0,
            max_decoding_length=_MAX_TARGET_TOKENS, disable_unk=True,
        ) if encoded else []
        decoded = [""] * len(encoded)
        for index, output in enumerate(outputs[:len(encoded)]):
            tokens = output.hypotheses[0] if output.hypotheses else []
            if tokens and tokens[0] == _TARGET_TOKEN and len(tokens) < _MAX_TARGET_TOKENS:
                decoded[index] = self.tokenizer.decode(tokens[1:]).strip()

        results = []
        for paragraphs in rows:
            parts = []
            valid = True
            for start, end in paragraphs:
                values = decoded[start:end]
                if values and not all(values):
                    valid = False
                parts.append(" ".join(values))
            results.append("\n".join(parts) if valid else "")
        return results


def translate_batch(texts, source_lang, progress_cb=None):
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            _ENGINE = OfflineTranslator(progress_cb or (lambda message: None))
        return _ENGINE.translate_batch(texts, source_lang)
