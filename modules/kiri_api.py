"""Kiri voice cloning API (https://www.kiritts.com/docs, Voice Clones)."""

import os
import wave

import requests

KIRI_BASE_URL = "https://api.kiritts.com/v1"


class KiriAPIError(RuntimeError):
    pass


def check_response(response, api_key=""):
    if 200 <= response.status_code < 300:
        return
    hints = {
        401: "Invalid API key. Save a valid Kiri key in Settings.",
        402: "Insufficient Kiri credits. Check your account balance.",
        403: "Access denied. Check your plan, voice ownership and API key IP restrictions.",
        409: "A voice with this name already exists. Choose another name.",
        429: "Kiri rate or credit limit reached. Check your account and retry later.",
    }
    try:
        body = response.json()
        detail = body.get("detail") or body.get("error") or ""
        if isinstance(detail, dict):
            detail = detail.get("message", "")
        detail = str(detail)[:400]
    except (ValueError, AttributeError):
        detail = ""
    if response.status_code == 403 and "your plan does not include api access" in detail.casefold():
        raise KiriAPIError(
            "Your Kiri plan does not include API access. "
            "Check billing in your Kiri dashboard and enable a plan with API access, "
            "then retry with a key from that account. "
            "You can also select OpenVoice V2 (local) to clone without the Kiri API."
        )
    message = f"Kiri API ({response.status_code}): {hints.get(response.status_code, 'Request failed.')} {detail}".strip()
    if api_key:
        message = message.replace(api_key, "[redacted]")
    raise KiriAPIError(message)


def create_voice_clone(name, sample_path, api_key, progress_cb=None):
    """Upload a prepared WAV once; return the exact voice id for speech."""
    api_key = (api_key or "").strip()
    if not api_key:
        raise KiriAPIError("Save your Kiri API key in Settings before cloning a voice.")
    name = name.strip()
    if not name:
        raise KiriAPIError("Enter a name for your cloned voice.")
    if not os.path.isfile(sample_path):
        raise KiriAPIError("Voice sample is missing. Upload a recording first.")
    if os.path.getsize(sample_path) >= 10 * 1024 * 1024:
        raise KiriAPIError("Kiri voice samples must be under 10 MB.")
    try:
        with wave.open(sample_path, "rb") as sample:
            duration = sample.getnframes() / sample.getframerate()
    except (OSError, wave.Error) as exc:
        raise KiriAPIError("Upload or record a valid voice sample first.") from exc
    if not 5 <= duration <= 30:
        raise KiriAPIError("Kiri voice samples must be 5–30 seconds long.")
    if progress_cb:
        progress_cb("Uploading your recording to Kiri and creating your voice…")
    try:
        with open(sample_path, "rb") as audio:
            response = requests.post(
                f"{KIRI_BASE_URL}/audio/voice-clones",
                headers={"Authorization": f"Bearer {api_key}"},
                data={"name": name},
                files={"file": (os.path.basename(sample_path), audio, "audio/wav")},
                timeout=(15, 300),
            )
    except requests.RequestException:
        # Do not retry a creation automatically: a timeout may have created it.
        raise KiriAPIError(
            "Could not confirm voice creation. Check your Kiri dashboard before retrying."
        ) from None
    check_response(response, api_key)
    try:
        clone = response.json()
        voice_id = clone["id"]
        if not isinstance(voice_id, str) or not voice_id.strip():
            raise ValueError("Missing voice id")
        if clone.get("status", "ready") != "ready":
            raise ValueError("Voice is not ready")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise KiriAPIError("Kiri did not return a ready voice. Check your dashboard before retrying.") from None
    return voice_id
