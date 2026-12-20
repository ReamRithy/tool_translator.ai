"""Selectable Khmer voices and their actual synthesis providers."""

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path


@dataclass(frozen=True)
class Voice:
    engine: str
    speaker: str
    gender: str = "unknown"


# Microsoft publishes these exact Khmer voice IDs. Do not rename another
# speaker to Nimol or create extra voices using pitch/rate offsets.
VOICES = {
    "Piseth (ប្រុស)": Voice("edge-tts", "km-KH-PisethNeural", "male"),
    "Sreymom (ស្រី)": Voice("edge-tts", "km-KH-SreymomNeural", "female"),
}
DEFAULT_VOICE = next(iter(VOICES))
PROFILE_PREFIX = "👤 "


def profile_label(name):
    return PROFILE_PREFIX + name


def profile_for_label(label):
    if not label.startswith(PROFILE_PREFIX):
        return None
    from modules.database_manager import db
    profile = db.get_voice_profile(label[len(PROFILE_PREFIX):])
    if not profile:
        raise ValueError("This custom voice profile was removed. Choose another voice or add it again.")
    return profile


def _profile_voice(profile):
    engine = {"kiri": "kiri-clone", "seed-vc": "seed-vc-clone",
              "voxpocket": "voxpocket-clone"}.get(profile.get("provider"), "openvoice-clone")
    return Voice(engine,
                 profile["name"], profile.get("gender", "unknown"))


def available_voices():
    """Built-in speakers plus saved profiles; keep the native catalog unchanged."""
    from modules.database_manager import db
    return {**VOICES, **{profile_label(p["name"]): _profile_voice(p) for p in db.get_voice_profiles()}}


@lru_cache(maxsize=64)
def _sample_digest(path, size, modified):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def profile_cache_identity(label):
    profile = profile_for_label(label)
    if profile is None:
        return ""
    fields = {key: profile.get(key, "") for key in ("provider", "sample_path", "gender", "kiri_voice_id", "base_engine")}
    if profile.get("provider") != "kiri":
        if profile.get("provider") == "voxpocket":
            from modules.voxpocket import cache_identity
            fields["reference_text"] = profile.get("reference_text", "")
            fields["model_version"] = cache_identity(profile.get("voxpocket_checkpoint", ""))
        if profile.get("provider") == "seed-vc":
            from modules.seed_voice import conversion_cache_identity
            fields["conversion_version"] = conversion_cache_identity(profile.get("seed_checkpoint", ""))
        path = Path(profile.get("sample_path", ""))
        if not path.is_file():
            raise ValueError("Custom voice sample is missing. Add a new recording in Manage Profiles.")
        info = path.stat()
        fields["sample_sha256"] = _sample_digest(str(path.resolve()), info.st_size, info.st_mtime_ns)
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def voice_for(label):
    profile = profile_for_label(label)
    if profile is not None:
        return _profile_voice(profile)
    try:
        return VOICES[label]
    except KeyError:
        raise ValueError("Choose an available voice from the voice menu.") from None


def speaker_voices(selected, speakers):
    """Keep speaker 1 on the selected voice; use distinct voices in its provider."""
    engine = voice_for(selected).engine
    pool = [selected] + [label for label, voice in VOICES.items()
                         if voice.engine == engine and label != selected]
    assigned = {}
    for speaker in speakers:
        if speaker and speaker not in assigned:
            assigned[speaker] = pool[len(assigned) % len(pool)]
    return [assigned.get(speaker, selected) for speaker in speakers]
