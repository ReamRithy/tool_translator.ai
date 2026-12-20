"""Direct browser handoff validation without contacting Gemini or using an account."""

from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from modules.gemini_managed_browser import (
    CDPConnection, ChromiumRuntime, GeminiBrowserError, GeminiManagedBrowser, fill_prompt, wait_for_response,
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

    def test_response_waits_until_streaming_stops_and_json_is_stable(self):
        connection = Mock()
        text = '{"request_id":"request-1","translations":[]}'
        connection.evaluate.side_effect = [
            {"kind": "waiting"},
            {"kind": "response", "text": text, "generating": True},
            {"kind": "response", "text": text, "generating": False},
            {"kind": "response", "text": text, "generating": False},
        ]
        self.assertEqual(wait_for_response(connection, "request-1", self.cancel(), Mock()), text)
        self.assertEqual(connection.evaluate.call_count, 4)
        connection.command.assert_not_called()

    def test_response_reader_can_be_cancelled_and_times_out_to_clipboard_fallback(self):
        connection = Mock()
        cancel = threading.Event()
        cancel.set()
        self.assertIsNone(wait_for_response(connection, "request-1", cancel, Mock()))
        connection.evaluate.assert_not_called()
        notify = Mock()
        self.assertIsNone(wait_for_response(connection, "request-1", self.cancel(), notify, timeout=0))
        self.assertEqual(notify.call_args.args[0], "manual_copy")

    def test_browser_reuses_its_tab_for_next_batch_and_closes_polling(self):
        first_ready, second_ready = threading.Event(), threading.Event()
        connection = Mock()

        def fill(conn, prompt, cancel, notify):
            (first_ready if prompt == "first" else second_ready).set()
            return True

        def read(conn, request_id, cancel, notify, **kwargs):
            cancel.wait(2)
            return None

        with patch("modules.gemini_managed_browser._runtime.new_page", return_value=connection) as new_page, \
                patch("modules.gemini_managed_browser.fill_prompt", side_effect=fill), \
                patch("modules.gemini_managed_browser.wait_for_response", side_effect=read):
            browser = GeminiManagedBrowser("id-1", "first")
            try:
                self.assertTrue(first_ready.wait(2))
                browser.start_batch("id-2", "second")
                self.assertTrue(second_ready.wait(2))
            finally:
                browser.close()
                browser._thread.join(2)
            self.assertFalse(browser._thread.is_alive())
            new_page.assert_called_once()
            connection.close.assert_called_once()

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
