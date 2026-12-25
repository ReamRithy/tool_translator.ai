"""Fill Gemini through a dedicated Chrome/Edge profile, without an extension.

Only the tab created for this translation session is controlled. Browser input is inserted
through Chromium's native input API and checked in the editor before reporting
success. Completed replies are returned directly to the app, one batch at a time.
Enter/submission and sign-in are always left to the user.
"""

import http.client
import json
import os
import queue
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import urlparse


PROFILE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "gemini_browser"
GEMINI_URL = "https://gemini.google.com/app"
DOM_HELPER = Path(__file__).resolve().parent.parent / "browser_extensions" / "gemini_subtitles" / "gemini-dom.js"


class GeminiBrowserError(RuntimeError):
    pass


def find_browser():
    for base in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                 os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                 os.environ.get("LOCALAPPDATA", "")):
        if base:
            for relative in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                candidate = Path(base) / relative
                if candidate.is_file():
                    return str(candidate)
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        candidate = shutil.which(name)
        if candidate:
            return candidate
    raise GeminiBrowserError("Chrome or Microsoft Edge was not found. Install one to fill Gemini automatically.")


def local_json(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise GeminiBrowserError("The Gemini browser connection is unavailable.")
        return json.loads(response.read())
    finally:
        connection.close()


class CDPConnection:
    def __init__(self, url):
        from websockets.sync.client import connect
        parsed = urlparse(url)
        if parsed.scheme != "ws" or parsed.hostname != "127.0.0.1":
            raise GeminiBrowserError("Refusing a browser connection outside this computer.")
        self._socket = connect(url, proxy=None, open_timeout=5, close_timeout=1, max_size=16 * 1024 * 1024)
        self._sequence = 0

    def command(self, method, params=None):
        self._sequence += 1
        sequence = self._sequence
        self._socket.send(json.dumps({"id": sequence, "method": method, "params": params or {}}))
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            message = json.loads(self._socket.recv(timeout=max(0.01, deadline - time.monotonic())))
            if message.get("id") != sequence:
                continue
            if "error" in message:
                raise GeminiBrowserError("Gemini browser command failed. Close its window and retry.")
            return message.get("result", {})
        raise GeminiBrowserError("Gemini browser did not respond. Close its window and retry.")

    def evaluate(self, expression):
        result = self.command("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                   "userGesture": True})
        if "exceptionDetails" in result:
            raise GeminiBrowserError("Gemini's input could not be inspected. Reload Gemini and retry.")
        return result.get("result", {}).get("value")

    def close(self):
        self._socket.close()


class ChromiumRuntime:
    """Reuse only this app's dedicated profile; never attach to personal profiles."""
    def __init__(self, profile_dir=PROFILE_DIR):
        self.profile_dir = Path(profile_dir)
        self._lock = threading.Lock()

    def _existing_endpoint(self):
        try:
            saved = json.loads((self.profile_dir / "studio-connection.json").read_text(encoding="utf-8"))
            port = saved["port"]
            if type(port) is not int or not 1 <= port <= 65535:
                return None
            current = local_json(port, "/json/version")
            if current.get("webSocketDebuggerUrl") == saved["webSocketDebuggerUrl"]:
                return saved
        except (OSError, ValueError, KeyError, TypeError, GeminiBrowserError):
            pass
        return None

    def endpoint(self, cancel):
        with self._lock:
            existing = self._existing_endpoint()
            if existing:
                return existing
            executable = find_browser()
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            with socket.socket() as available:
                available.bind(("127.0.0.1", 0))
                port = available.getsockname()[1]
            subprocess.Popen(
                [executable, f"--user-data-dir={self.profile_dir.resolve()}",
                 f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
                 "--no-first-run", "--no-default-browser-check", "about:blank"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            deadline = time.monotonic() + 25
            while not cancel.is_set() and time.monotonic() < deadline:
                try:
                    data = local_json(port, "/json/version")
                    url = data["webSocketDebuggerUrl"]
                    if urlparse(url).hostname != "127.0.0.1":
                        raise GeminiBrowserError("Invalid local browser address.")
                    endpoint = {"port": port, "webSocketDebuggerUrl": url}
                    (self.profile_dir / "studio-connection.json").write_text(json.dumps(endpoint), encoding="utf-8")
                    return endpoint
                except (OSError, ValueError, KeyError, GeminiBrowserError):
                    cancel.wait(0.25)
            if cancel.is_set():
                raise GeminiBrowserError("Gemini handoff cancelled.")
            raise GeminiBrowserError(
                "Could not connect to the dedicated Gemini browser. Close its windows and retry. "
                "Your browser may have a policy that disables automation."
            )

    def new_page(self, cancel):
        endpoint = self.endpoint(cancel)
        browser = CDPConnection(endpoint["webSocketDebuggerUrl"])
        try:
            target = browser.command("Target.createTarget", {"url": GEMINI_URL, "newWindow": True})["targetId"]
        finally:
            browser.close()
        deadline = time.monotonic() + 10
        while not cancel.is_set() and time.monotonic() < deadline:
            for page in local_json(endpoint["port"], "/json/list"):
                if page.get("id") == target and page.get("webSocketDebuggerUrl"):
                    connection = CDPConnection(page["webSocketDebuggerUrl"])
                    connection.command("Page.bringToFront")
                    return connection
            cancel.wait(0.25)
        raise GeminiBrowserError("The new Gemini tab did not open. Please retry.")


_runtime = ChromiumRuntime()


def _editor_expression(helper, action):
    return helper + "\n(() => {\n" + """
        if (location.origin !== 'https://gemini.google.com') return {kind: 'sign_in'};
        const signIn = document.querySelector('a[href*="accounts.google.com/ServiceLogin"], a[href*="accounts.google.com/signin"]');
        if (signIn && signIn.getClientRects().length) return {kind: 'sign_in'};
        const dom = globalThis.KhmerGeminiDOM;
        const editor = dom.composer(document);
        if (!editor) return {kind: 'loading'};
    """ + action + "\n})()"


def fill_prompt(connection, prompt, cancel, notify, timeout=300):
    """Native browser input, followed by exact full-text verification; never Send."""
    helper = DOM_HELPER.read_text(encoding="utf-8")
    inspect = _editor_expression(helper, "return {kind: 'editor', empty: !dom.text(editor)};")
    focus = _editor_expression(helper, """
        if (dom.text(editor)) return {kind: 'draft'};
        dom.focusEnd(document, editor);
        const active = document.activeElement;
        return {kind: 'focused', focused: active === editor || (!!active && editor.contains(active))};
    """)
    verify = _editor_expression(helper, """
        const expected = """ + json.dumps(prompt, ensure_ascii=False) + """;
        const complete = dom.matchesPrompt(editor, expected);
        if (complete) dom.focusEnd(document, editor);
        return {kind: 'verified', complete, length: dom.text(editor).length};
    """)
    deadline = time.monotonic() + timeout
    while not cancel.is_set() and time.monotonic() < deadline:
        try:
            status = connection.evaluate(inspect) or {}
        except GeminiBrowserError:
            # A sign-in/navigation can temporarily destroy the JS context.
            cancel.wait(0.5)
            continue
        if status.get("kind") == "sign_in":
            notify("waiting_login", "Sign in to Gemini in the opened browser. All rows will be filled after sign-in.")
        elif status.get("kind") != "editor":
            notify("waiting_editor", "Waiting for Gemini's input. Finish sign-in or any Gemini welcome screen yourself.")
        else:
            if not status.get("empty"):
                raise GeminiBrowserError("Gemini already has a draft. Start a new chat and click the Gemini button again.")
            if cancel.is_set():
                return False
            focused = connection.evaluate(focus) or {}
            if focused.get("kind") != "focused" or not focused.get("focused"):
                raise GeminiBrowserError("Could not focus Gemini's input. Click a new chat and retry.")
            notify("claimed", "Filling all subtitle rows into Gemini…")
            if cancel.is_set():
                return False
            connection.command("Input.insertText", {"text": prompt})
            # Do not reinsert on a mismatch: that could duplicate the transcript.
            for _ in range(12):
                if cancel.is_set():
                    return False
                checked = connection.evaluate(verify) or {}
                if checked.get("complete"):
                    notify("inserted", "All subtitle rows are in Gemini. Press Enter to translate them into Khmer.")
                    return True
                cancel.wait(0.15)
            raise GeminiBrowserError("Gemini did not retain the complete subtitle prompt. Nothing was submitted. Please retry in a new chat.")
        cancel.wait(0.5)
    if not cancel.is_set():
        raise GeminiBrowserError("Timed out waiting for Gemini. Finish signing in, then click the Gemini button again.")
    return False


def wait_for_response(connection, request_id, cancel, notify, timeout=900, previous=None):
    """Wait for stable, non-streaming JSON; row validation happens in the UI."""
    helper = DOM_HELPER.read_text(encoding="utf-8")
    expression = helper + "\n(() => {\n" + """
        if (location.origin !== 'https://gemini.google.com') return {kind: 'waiting'};
        return globalThis.KhmerGeminiDOM.response(document, """ + json.dumps(request_id) + ");\n})()"
    deadline = time.monotonic() + timeout
    stable = None
    while not cancel.is_set() and time.monotonic() < deadline:
        try:
            reply = connection.evaluate(expression) or {}
        except GeminiBrowserError:
            stable = None
            cancel.wait(0.75)
            continue
        text = reply.get("text")
        if (reply.get("kind") == "response" and not reply.get("generating")
                and isinstance(text, str) and request_id in text and text != previous):
            if text == stable:
                return text
            stable = text
        else:
            stable = None
        cancel.wait(0.75)
    if not cancel.is_set():
        notify("manual_copy", "Automatic reading timed out. Copy Gemini's complete JSON response to import this batch.")
    return None


class GeminiManagedBrowser:
    def __init__(self, request_id, prompt):
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._batch_cancel = threading.Event()
        self._jobs = queue.Queue()
        self._response = None
        self._state = ("starting", "Opening the dedicated Gemini browser…")
        self.start_batch(request_id, prompt)
        self._thread = threading.Thread(target=self._run, daemon=True, name="gemini-browser-fill")
        self._thread.start()

    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def response(self):
        with self._lock:
            return self._response

    def is_alive(self):
        return not self._cancel.is_set() and self._thread.is_alive()

    def start_batch(self, request_id, prompt):
        """Reuse this session's tab; interrupt a previous clipboard-completed batch."""
        with self._lock:
            self._batch_cancel.set()
            self._batch_cancel = threading.Event()
            self.request_id, self.prompt = request_id, prompt
            self._response = None
            self._state = ("starting", "Preparing the next subtitle batch…")
            self._jobs.put((request_id, prompt, self._batch_cancel))

    def _notify(self, state, message):
        with self._lock:
            self._state = (state, message)

    def _run(self):
        connection = None
        try:
            connection = _runtime.new_page(self._cancel)
            while not self._cancel.is_set():
                try:
                    request_id, prompt, cancel = self._jobs.get(timeout=0.5)
                except queue.Empty:
                    continue
                if cancel.is_set():
                    continue

                def notify(state, message):
                    if not cancel.is_set():
                        self._notify(state, message)

                if not fill_prompt(connection, prompt, cancel, notify):
                    continue
                previous = None
                while not cancel.is_set():
                    result = wait_for_response(connection, request_id, cancel, notify, previous=previous)
                    if result is None:
                        break
                    previous = result
                    with self._lock:
                        if not cancel.is_set() and self.request_id == request_id:
                            self._response = result
        except ImportError:
            self._notify("error", "Browser support is missing. Install requirements.txt and restart the studio.")
        except GeminiBrowserError as exc:
            if not self._cancel.is_set():
                self._notify("error", str(exc))
        except Exception:
            if not self._cancel.is_set():
                self._notify("error", "The Gemini browser disconnected. Close its window and click the Gemini button again.")
        finally:
            if connection:
                connection.close()

    def close(self):
        # Keep Gemini open for the user to press Enter/read/Copy. Only stop work.
        self._cancel.set()
        self._batch_cancel.set()
