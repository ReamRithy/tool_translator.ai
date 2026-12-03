# Gemini subtitle connection (Chrome / Edge)

This is the older optional extension transport. The studio now uses a dedicated
Chrome/Edge window to fill Gemini directly, and **does not require this extension**.
See the main project README for the current workflow.

Install once in the browser you use to open Gemini:

1. Open `chrome://extensions` (Chrome) or `edge://extensions` (Edge).
2. Turn on **Developer mode**.
3. Click **Load unpacked** and select this directory, which contains `manifest.json`.
4. Leave Khmer AI Voice Studio running. In Subtitle Studio, click **បកប្រែជាមួយ Gemini**.
5. Sign in to Gemini if needed. All subtitle rows and the Khmer translation instructions
   are filled into Gemini's input automatically. **Press Enter** to start the translation.
6. When Gemini has finished, click **Copy** on its complete JSON response/code block.
   The desktop app imports it automatically, including while its window is in the background.

These installation steps follow the [Chrome extension guide](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked).

If the browser asks to allow the extension to connect to the local app, allow it.
The connection uses a temporary port on `127.0.0.1` and a new random token for each
request. The extension runs only on `gemini.google.com`; it has no clipboard permission
and does not read unrelated tabs. It receives only the subtitle request you send.
It does not receive API keys. No separate service or Python package is required.

The app also copies the complete prompt to the clipboard. If the extension is
unavailable or Gemini changes its editor, paste it into Gemini yourself and press Enter.
Copying the response still imports it automatically. Never omit row IDs, timestamps
or `request_id`. Incomplete, stale and mismatched replies leave the table untouched.

Your browser must support Manifest V3 (current Chrome or Edge). Reload the extension
on the extensions page after updating these files. Other browsers can use the
manual-paste fallback. Browser login, Gemini limits and Gemini's response size limits
still apply; translation quality is determined by Gemini, while the studio preserves
the original row timelines.
