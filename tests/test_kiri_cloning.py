"""Kiri contract and routing tests; no account, network or model needed."""

from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import requests

from modules.database_manager import DatabaseManager
from modules.kiri_api import create_voice_clone, check_response, KiriAPIError
from modules.text_to_speech import TextToSpeech, TextToSpeechError, VoiceCloneEngine


class KiriCloningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sample = self.root / "reference.wav"
        with wave.open(str(self.sample), "wb") as audio:
            audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x01\x02" * 24000 * 8)

    def tearDown(self):
        self.temp.cleanup()

    def response(self, status=200, body=None):
        return Mock(status_code=status, json=Mock(return_value=body or {"id": "My Voice", "status": "ready"}),
                    headers={"Content-Type": "audio/wav"}, content=b"RIFF-test-audio")

    def test_creation_uses_multipart_and_exact_server_voice_id(self):
        with patch("modules.kiri_api.requests.post", return_value=self.response()) as post:
            self.assertEqual(create_voice_clone("My Voice", str(self.sample), "test-key"), "My Voice")
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.kiritts.com/v1/audio/voice-clones")
        self.assertEqual(kwargs["data"], {"name": "My Voice"})
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer test-key"})
        self.assertEqual(kwargs["files"]["file"][2], "audio/wav")
        self.assertTrue(kwargs["files"]["file"][1].closed)

    def test_missing_key_and_invalid_duration_do_not_upload(self):
        with patch("modules.kiri_api.requests.post") as post:
            with self.assertRaises(KiriAPIError):
                create_voice_clone("My Voice", str(self.sample), "")
            with wave.open(str(self.sample), "wb") as audio:
                audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\0\0" * 24000 * 4)
            with self.assertRaises(KiriAPIError):
                create_voice_clone("My Voice", str(self.sample), "test-key")
        post.assert_not_called()

    def test_creation_failures_are_actionable_and_never_retried(self):
        for status in (401, 402, 403, 409, 422, 429, 500):
            with self.subTest(status=status), patch("modules.kiri_api.requests.post", return_value=self.response(status, {"detail": "test-key"})) as post:
                with self.assertRaises(KiriAPIError) as error:
                    create_voice_clone("My Voice", str(self.sample), "test-key")
                self.assertNotIn("test-key", str(error.exception))
                post.assert_called_once()
        with patch("modules.kiri_api.requests.post", side_effect=requests.Timeout) as post:
            with self.assertRaisesRegex(KiriAPIError, "dashboard before retrying"):
                create_voice_clone("My Voice", str(self.sample), "test-key")
            post.assert_called_once()

    def test_malformed_or_pending_creation_is_not_saved_as_ready(self):
        for body in ({"name": "missing id"}, {"id": ""}, {"id": "Voice", "status": "processing"}):
            with patch("modules.kiri_api.requests.post", return_value=self.response(body=body)):
                with self.assertRaises(KiriAPIError):
                    create_voice_clone("My Voice", str(self.sample), "test-key")

    def test_plan_rejection_explains_account_action_without_unrelated_causes(self):
        response = self.response(403, {"detail": "Your plan does not include API access."})
        with self.assertRaises(KiriAPIError) as error:
            check_response(response)
        message = str(error.exception)
        self.assertIn("billing", message)
        self.assertIn("OpenVoice V2 (local)", message)
        self.assertNotIn("IP restrictions", message)

    def test_other_permission_errors_keep_their_actual_reason(self):
        response = self.response(403, {"error": {"message": "This API key cannot be used from your IP address."}})
        with self.assertRaisesRegex(KiriAPIError, "IP address"):
            check_response(response)

    def test_clone_speech_uses_exact_id_model_and_wav_without_local_models(self):
        output = self.root / "output.wav"
        profile = {"name": "Local label", "provider": "kiri", "kiri_voice_id": "Exact Server Voice"}
        with patch("modules.text_to_speech.KIRI_API_KEY", "test-key"), \
                patch("modules.text_to_speech._requests.post", return_value=self.response()) as post, \
                patch.object(TextToSpeech, "_get_audio_duration", return_value=1.0), \
                patch("modules.voice_cloning.openvoice_cloner.require_available") as local:
            result = VoiceCloneEngine().generate("សួស្តី", profile, out_path=str(output))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["voice"], "Exact Server Voice")
        self.assertEqual(payload["model"], "kiritts")
        self.assertEqual(payload["response_format"], "wav")
        self.assertEqual(result.engine_used, "kiri-clone")
        self.assertEqual(result.voice, "Local label")
        self.assertEqual(output.read_bytes(), b"RIFF-test-audio")
        local.assert_not_called()

    def test_clone_failures_never_substitute_an_edge_voice(self):
        for status in (401, 403, 429, 500):
            tts = TextToSpeech(engine="kiri-clone", api_key="test-key")
            tts.kiri_voice_id = "My Voice"
            with self.subTest(status=status), \
                    patch("modules.text_to_speech._requests.post", return_value=self.response(status, {"detail": "denied"})), \
                    patch.object(tts, "_generate_edge_tts") as edge:
                with self.assertRaises(TextToSpeechError):
                    tts.generate("សួស្តី", out_path=str(self.root / "out.mp3"))
                edge.assert_not_called()

    def test_old_database_migrates_and_round_trips_both_providers(self):
        path = str(self.root / "old.db")
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE voice_profiles (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sample_path TEXT, gender TEXT, pitch_offset REAL, speed_offset REAL, notes TEXT, created_at TEXT)")
            connection.execute("INSERT INTO voice_profiles VALUES (1, 'Old Voice', 'sample.wav', 'neutral', 0, 0, '', '2026-01-01')")
        connection.close()
        database = DatabaseManager(path)
        try:
            self.assertEqual(database.get_voice_profile("Old Voice")["provider"], "openvoice")
            database.save_voice_profile("My Voice", str(self.sample), provider="kiri", kiri_voice_id="Exact ID")
            database._init_schema()
            self.assertEqual(database.get_voice_profile("My Voice")["kiri_voice_id"], "Exact ID")
            self.assertEqual(len(database.get_voice_profiles()), 2)
        finally:
            database.close()


if __name__ == "__main__":
    unittest.main()
