"""Headless browser integration check using only a local fake Gemini editor.

No Gemini requests, account, personal browser profile or clipboard are used.
Run: .\venv311\Scripts\python.exe scripts\check_gemini_browser.py
"""

import http.server
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from modules.gemini_handoff import GeminiHandoff
from modules.gemini_managed_browser import CDPConnection, find_browser, local_json, fill_prompt
from modules.subtitle_generator import SubtitleLine
import modules.gemini_managed_browser as managed


HTML = """<!doctype html><html><body>
<rich-textarea><div class="ql-editor" role="textbox" contenteditable="true"
style="white-space:pre-wrap;min-height:200px;width:800px"></div></rich-textarea>
<button class="send-button">Send</button>
<script>
globalThis.sent=0;globalThis.trustedInput=false;
const editor=document.querySelector('[contenteditable]');
editor.addEventListener('input', event=>{
  globalThis.trustedInput=event.isTrusted;
  if(!event.isTrusted) editor.textContent='';
});
editor.addEventListener('keydown',event=>{
  if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();globalThis.sent++;}
});
document.querySelector('button').addEventListener('click',()=>globalThis.sent++);
</script></body></html>"""


def main():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    (ROOT / ".cache").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gemini_native_check_", dir=ROOT / ".cache") as temporary:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        with socket.socket() as available:
            available.bind(("127.0.0.1", 0))
            port = available.getsockname()[1]
        process = subprocess.Popen(
            [find_browser(), "--headless=new", f"--user-data-dir={temporary}",
             f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
             "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        browser = page = None
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    endpoint = local_json(port, "/json/version")
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError("Headless Chrome/Edge did not open its local test endpoint.")
            browser = CDPConnection(endpoint["webSocketDebuggerUrl"])
            target = browser.command("Target.createTarget", {"url": origin})["targetId"]
            for _ in range(40):
                candidates = local_json(port, "/json/list")
                found = next((item for item in candidates if item.get("id") == target), None)
                if found:
                    break
                time.sleep(0.1)
            page = CDPConnection(found["webSocketDebuggerUrl"])
            source = [SubtitleLine(i, i * .1234567, i * .1234567 + .8, f"你好朋友，第{i}行。我们去哪里？\n再见。") for i in range(1, 90)]
            prompt = GeminiHandoff.from_lines(source).prompt()
            states = []
            original = managed._editor_expression

            def local_fixture_expression(helper, action):
                return original(helper, action).replace("location.origin !== 'https://gemini.google.com'",
                                                        "location.origin !== " + json.dumps(origin))

            with patch.object(managed, "_editor_expression", side_effect=local_fixture_expression):
                try:
                    assert fill_prompt(page, prompt, threading.Event(), lambda state, message: states.append(state), timeout=15)
                except Exception:
                    observed = page.evaluate("({text:document.querySelector('[contenteditable]').innerText, trusted:trustedInput, html:document.querySelector('[contenteditable]').innerHTML})")
                    print("Fixture expected:", repr(prompt[:250]), "length", len(prompt), flush=True)
                    print("Fixture observed:", repr(observed["text"][:250]), "length", len(observed["text"]), "native", observed["trusted"], flush=True)
                    print("Fixture HTML:", repr(observed["html"][:350]), flush=True)
                    raise
            actual = page.evaluate("({text:document.querySelector('[contenteditable]').innerText, trusted:trustedInput, sent, focused:document.activeElement===document.querySelector('[contenteditable]')})")
            # Bare contenteditable can display extra blank paragraphs. The
            # complete source payload must still match every character exactly.
            expected_data = json.loads(prompt.split("SUBTITLE DATA:\n", 1)[1])
            actual_data = json.loads(actual["text"].split("SUBTITLE DATA:\n", 1)[1])
            assert actual_data == expected_data, "Subtitle data was truncated or altered"
            assert actual["text"].split() == prompt.split(), "Prompt words were truncated or altered"
            assert actual["trusted"] is True, "Browser did not emit native input"
            assert actual["sent"] == 0, "The request was submitted without the user's Enter"
            assert actual["focused"] is True, "Gemini's input was not focused"
            assert states[-1] == "inserted"
            # Simulate the user's Enter only on this local fixture, never Gemini.
            page.command("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            page.command("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            assert page.evaluate("sent") == 1
            print(f"PASS: all 89 Chinese rows ({len(prompt)} characters) inserted as native browser input.")
            print("PASS: complete text verified, cursor focused, no automatic submission; one Enter submits once.")
        finally:
            if page:
                page.close()
            if browser:
                try:
                    browser.command("Browser.close")
                except Exception:
                    pass
                browser.close()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
