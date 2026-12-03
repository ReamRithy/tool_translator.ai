"""Direct browser handoff validation without contacting Gemini or using an account."""

from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from modules.gemini_managed_browser import (
    CDPConnection, ChromiumRuntime, GeminiBrowserError, fill_prompt,
)


class ManagedGeminiTests(unittest.TestCase):
    def cancel(self):
        cancel = Mock()
        cancel.is_set.return_value = False
        return cancel

    def test_waits_for_sign_in_then_inserts_every_row_once_and_verifies_before_success(self):
        connection = Mock()
        connection.evaluate.side_effect = [
            {"kind": "sign_in"}, {"kind": "loading"},
            {"kind": "editor", "empty": True}, {"kind": "focused", "focused": True},
            {"kind": "verified", "complete": True},
        ]
        prompt = "你好\n再见\nTranslate all rows into Khmer"
        notify = Mock()
        self.assertTrue(fill_prompt(connection, prompt, self.cancel(), notify))
        connection.command.assert_called_once_with("Input.insertText", {"text": prompt})
        self.assertEqual([call.args[0] for call in notify.call_args_list],
                         ["waiting_login", "waiting_editor", "claimed", "inserted"])
        self.assertNotIn("dispatchKeyEvent", str(connection.command.call_args_list))

    def test_existing_draft_is_never_overwritten(self):
        connection = Mock()
        connection.evaluate.return_value = {"kind": "editor", "empty": False}
        with self.assertRaisesRegex(GeminiBrowserError, "already has a draft"):
            fill_prompt(connection, "new text", self.cancel(), Mock())
        connection.command.assert_not_called()

    def test_focus_failure_does_not_type_into_an_unverified_element(self):
        connection = Mock()
        connection.evaluate.side_effect = [{"kind": "editor", "empty": True}, {"kind": "focused", "focused": False}]
        with self.assertRaisesRegex(GeminiBrowserError, "focus"):
            fill_prompt(connection, "new text", self.cancel(), Mock())
        connection.command.assert_not_called()

    def test_partial_input_is_not_reported_ready_and_is_not_inserted_twice(self):
        connection = Mock()
        connection.evaluate.side_effect = [
            {"kind": "editor", "empty": True}, {"kind": "focused", "focused": True},
            *[{"kind": "verified", "complete": False}] * 12,
        ]
        notify = Mock()
        with self.assertRaisesRegex(GeminiBrowserError, "did not retain the complete"):
            fill_prompt(connection, "complete text", self.cancel(), notify)
        connection.command.assert_called_once_with("Input.insertText", {"text": "complete text"})
        self.assertNotIn("inserted", [call.args[0] for call in notify.call_args_list])

    def test_cancel_before_input_does_not_type(self):
        connection = Mock()
        cancel = threading.Event()
        cancel.set()
        self.assertFalse(fill_prompt(connection, "new text", cancel, Mock()))
        connection.command.assert_not_called()

    def test_remote_browser_debugging_urls_are_refused(self):
        with self.assertRaisesRegex(GeminiBrowserError, "outside this computer"):
            CDPConnection("ws://example.com/devtools/page/123")

    def test_launch_uses_only_dedicated_profile_and_loopback_not_user_default_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = ChromiumRuntime(Path(directory) / "studio-profile")
            endpoint = {"webSocketDebuggerUrl": "ws://127.0.0.1:12345/devtools/browser/only-studio"}
            with patch.object(runtime, "_existing_endpoint", return_value=None), \
                    patch("modules.gemini_managed_browser.find_browser", return_value="chrome.exe"), \
                    patch("modules.gemini_managed_browser.local_json", return_value=endpoint), \
                    patch("modules.gemini_managed_browser.subprocess.Popen") as launch:
                runtime.endpoint(threading.Event())
            args = launch.call_args.args[0]
            self.assertIn(f"--user-data-dir={runtime.profile_dir.resolve()}", args)
            self.assertIn("--remote-debugging-address=127.0.0.1", args)
            self.assertNotIn("--remote-allow-origins=*", args)
            self.assertNotIn("--disable-web-security", args)


if __name__ == "__main__":
    unittest.main()
