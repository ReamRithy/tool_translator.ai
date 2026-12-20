"""A fine-tuned voice must never affect another profile or reuse its cached speech."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import torch
from safetensors.torch import save_file

from modules.database_manager import DatabaseManager
from modules.seed_voice import performance_options
from modules.voice_catalog import profile_label, profile_cache_identity
from modules.voice_cloning import write_wav
from scripts.seed_finetune import FineTunedWeights, checkpoint_path, file_digest


class FineTunedSeedVoiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / "cfm/model.pth"
        self.base.parent.mkdir()
        self.base.write_bytes(b"seed-vc-test-model")
        (self.root / "finetuned").mkdir()
        self.model = torch.nn.Linear(2, 1)
        self.original = {k: v.clone() for k, v in self.model.state_dict().items()}
        self.weights = FineTunedWeights(self.model, self.base)
        self.reference = self.root / "sample.wav"
        write_wav(self.reference, np.full(24000 * 8, .12, dtype=np.float32))
        self.ref_hash = file_digest(self.reference)

    def checkpoint(self, name, value):
        temp = self.root / "training.safetensors"
        save_file({name: torch.full_like(self.original[name], value)}, str(temp),
                  metadata={"base_sha256": file_digest(self.base), "reference_sha256": self.ref_hash})
        key = file_digest(temp)
        temp.replace(checkpoint_path(self.root, key))
        return key

    def test_switching_between_partial_models_and_base_restores_all_parameters(self):
        a = self.checkpoint("weight", 2.)
        b = self.checkpoint("bias", 3.)
        self.weights.select(a, self.ref_hash)
        torch.testing.assert_close(self.model.weight, torch.full_like(self.model.weight, 2.))
        self.weights.select(b, self.ref_hash)
        torch.testing.assert_close(self.model.weight, self.original["weight"])
        torch.testing.assert_close(self.model.bias, torch.full_like(self.model.bias, 3.))
        self.weights.select("", "")
        for name, tensor in self.model.state_dict().items():
            torch.testing.assert_close(tensor, self.original[name])

    def test_wrong_recording_or_corrupt_weights_fail_instead_of_using_another_voice(self):
        key = self.checkpoint("weight", 2.)
        with self.assertRaisesRegex(ValueError, "recording"):
            self.weights.select(key, "different")
        self.weights.select(key, self.ref_hash)
        with self.assertRaisesRegex(ValueError, "recording"):
            self.weights.select(key, "changed while active")
        self.weights.select("", "")
        checkpoint_path(self.root, key).write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "damaged"):
            self.weights.select(key, self.ref_hash)
        with self.assertRaises(ValueError):
            self.weights.select("../another-model", self.ref_hash)
        torch.testing.assert_close(self.model.weight, self.original["weight"])

    def test_profile_persists_quality_and_invalidates_cached_speech_after_retraining(self):
        database = DatabaseManager(str(self.root / "profiles.db"))
        self.addCleanup(database.close)
        database.save_setting("seed_voice_mode", "fast")
        identities = set()
        with patch("modules.database_manager.db", database):
            for tag in ("", "first", "second"):
                key = hashlib.sha256(tag.encode()).hexdigest() if tag else ""
                database.save_voice_profile("Narrator", str(self.reference), provider="seed-vc",
                                            base_engine="khmer-vits", seed_checkpoint=key)
                saved = database.get_voice_profile("Narrator")
                self.assertEqual(saved["seed_checkpoint"], key)
                self.assertEqual(performance_options(key)["mode"], "quality" if tag else "fast")
                identities.add(profile_cache_identity(profile_label("Narrator")))
        self.assertEqual(len(identities), 3)


if __name__ == "__main__":
    unittest.main()
