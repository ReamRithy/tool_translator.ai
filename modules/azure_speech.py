"""Azure Speech REST synthesis; explicit credentials, no provider substitution."""

import os
from pathlib import Path
import re
import tempfile
from xml.sax.saxutils import escape


def credentials():
    from modules.database_manager import db
    return (db.get_setting("azure_speech_key", "") or os.environ.get("AZURE_SPEECH_KEY", ""),
            db.get_setting("azure_speech_region", "") or os.environ.get("AZURE_SPEECH_REGION", ""))


class AzureSpeechError(RuntimeError):
    def __init__(self, message, status=0, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def synthesize_to_file(text, voice, out_path, speed=1.0, pitch=0.0, progress_cb=None):
    import requests
    from modules.voice_cloning import export_clone
    from modules.speech_retry import retry_after_seconds
    key, region = credentials()
    if not key or not region:
        raise AzureSpeechError("Save your Azure Speech Key and Region in Settings to use Azure voices.", 401)
    if not re.fullmatch(r"[a-z0-9-]+", region):
        raise AzureSpeechError("Enter an Azure region such as southeastasia (not a URL).")
    if voice not in {"km-KH-PisethNeural", "km-KH-SreymomNeural"}:
        raise AzureSpeechError("Choose a supported Azure Khmer voice.")
    destination = Path(out_path).resolve()
    if destination.suffix.lower() not in {".wav", ".mp3"}:
        raise AzureSpeechError("Save Azure speech as WAV or MP3.")
    if progress_cb:
        progress_cb(f"Azure Speech: generating {voice}…")
    body = (f'<speak version="1.0" xml:lang="km-KH"><voice name="{voice}">'
            f'{escape(text)}</voice></speak>').encode("utf-8")
    try:
        response = requests.post(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
                                 headers={"Ocp-Apim-Subscription-Key": key,
                                          "Content-Type": "application/ssml+xml",
                                          "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
                                          "User-Agent": "KhmerAIVoiceStudio"},
                                 data=body, timeout=(15, 150))
    except requests.RequestException:
        raise AzureSpeechError("Could not reach Azure Speech. Check your connection and Region.") from None
    with response:
        if response.status_code != 200:
            message = {401: "Azure rejected the Speech Key or Region.",
                       403: "Azure denied speech access. Check the resource and subscription.",
                       429: "Azure Speech rate limit reached. Please retry later."}.get(
                           response.status_code, f"Azure Speech failed (HTTP {response.status_code}).")
            raise AzureSpeechError(message, response.status_code,
                                   retry_after_seconds(response.headers.get("Retry-After")))
        content = response.content
    if len(content) < 44 or content[:4] != b"RIFF" or content[8:12] != b"WAVE":
        raise AzureSpeechError("Azure returned no valid speech audio.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="azure_tts_", dir=destination.parent) as temp:
        raw = Path(temp) / "raw.wav"
        ready = Path(temp) / ("ready" + destination.suffix.lower())
        raw.write_bytes(content)
        export_clone(str(raw), str(ready), speed, pitch)
        ready.replace(destination)
