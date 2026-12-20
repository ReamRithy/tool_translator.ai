"""Local subtitle speaker clustering with WeSpeaker embeddings (CC BY 4.0).

Groups voices, without recognizing identities or cloning them. Each subtitle
receives its dominant speaker; overlaps and very short utterances are imperfect.
"""

import hashlib
import json
import math
from pathlib import Path
import subprocess
from threading import Lock

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models" / "wespeaker"
MODEL_REPO = "Wespeaker/wespeaker-voxceleb-resnet34-LM"
MODEL_REVISION = "f0c48c298fd835726c27956a5d617bad7115627e"
MODEL_FILE = "voxceleb_resnet34_LM.onnx"
MODEL_HASH = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
_LOCK = Lock()
_SESSION = None


class SpeakerDetectionError(RuntimeError):
    pass


def ensure_model(progress_cb=None):
    from huggingface_hub import hf_hub_download
    path = MODEL_DIR / MODEL_FILE
    if not path.is_file():
        if progress_cb:
            progress_cb("Downloading local speaker detection model (27 MB, once)…")
        hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION,
                        local_dir=str(MODEL_DIR), token=False)
        hf_hub_download(MODEL_REPO, "README.md", revision=MODEL_REVISION,
                        local_dir=str(MODEL_DIR), token=False)
    if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_HASH:
        raise SpeakerDetectionError("Speaker model integrity check failed. Restore models/wespeaker.")
    return path


def _session(notify):
    global _SESSION
    with _LOCK:
        if _SESSION is None:
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            _SESSION = ort.InferenceSession(str(ensure_model(notify)), sess_options=options,
                                           providers=["CPUExecutionProvider"])
        return _SESSION


def embedding(audio, session):
    import numpy as np
    import kaldi_native_fbank as knf
    # Official WeSpeaker frontend: 16 kHz, 80-bin Kaldi fbank, Hamming, CMN.
    opts = knf.FbankOptions()
    opts.frame_opts.samp_freq = 16000
    opts.frame_opts.dither = 0
    opts.frame_opts.window_type = "hamming"
    opts.mel_opts.num_bins = 80
    fbank = knf.OnlineFbank(opts)
    fbank.accept_waveform(16000, (audio * 32768).tolist())
    fbank.input_finished()
    feats = np.stack([fbank.get_frame(i) for i in range(fbank.num_frames_ready)]).astype(np.float32)
    feats -= feats.mean(axis=0, keepdims=True)
    vector = session.run(None, {session.get_inputs()[0].name: feats[None]})[0].reshape(-1)
    norm = np.linalg.norm(vector)
    if not np.isfinite(vector).all() or norm <= 1e-8:
        raise SpeakerDetectionError("Could not extract a usable speaker from this audio.")
    return vector / norm


def cluster_embeddings(vectors, threshold=.45):
    import numpy as np
    if len(vectors) == 1:
        return ["Speaker 1"]
    from sklearn.cluster import AgglomerativeClustering
    labels = AgglomerativeClustering(n_clusters=None, metric="cosine", linkage="average",
                                     distance_threshold=threshold).fit_predict(np.stack(vectors))
    stable = {}
    return [stable.setdefault(int(label), f"Speaker {len(stable) + 1}") for label in labels]


def detect_speakers(media_path, timings, progress_cb=None):
    import numpy as np
    from modules.video_processor import _ffmpeg_bin
    notify = progress_cb or (lambda message: None)
    path = Path(media_path)
    if not path.is_file():
        raise SpeakerDetectionError("Import the original video/audio before using Auto Detect Speaker.")
    timings = [(float(start), float(end)) for start, end in timings]
    if not timings:
        return []
    if any(not math.isfinite(start + end) or start < 0 or end <= start for start, end in timings):
        raise SpeakerDetectionError("Speaker detection needs valid subtitle start and end times.")
    stat = path.stat()
    signature = [str(path.resolve()), stat.st_size, stat.st_mtime_ns, timings, MODEL_REVISION, "cluster-v1"]
    key = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    directory = ROOT / "audio" / "speaker_cache"
    directory.mkdir(parents=True, exist_ok=True)
    cache = directory / f"{key}.json"
    if cache.is_file():
        try:
            speakers = json.loads(cache.read_text(encoding="utf-8"))
            if isinstance(speakers, list) and len(speakers) == len(timings) and all(isinstance(s, str) for s in speakers):
                notify("Reusing detected subtitle speakers…")
                return speakers
        except (ValueError, OSError):
            pass
    notify("Auto Detect Speaker: analyzing original audio locally…")
    session = _session(notify)
    decoded = subprocess.run([_ffmpeg_bin(), "-nostdin", "-v", "error", "-i", str(path),
                              "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if decoded.returncode:
        err_tail = decoded.stderr.decode(errors="replace").strip()[-300:]
        detail = f" ({err_tail})" if err_tail else ""
        raise SpeakerDetectionError(f"Could not decode the original audio for speaker detection{detail}.")
    audio = np.frombuffer(decoded.stdout, dtype="<f4")

    def _collect(min_samples: int, min_rms: float):
        vecs, pos = [], []
        # Bound the analysis window per line. Keep subtitle timings untouched.
        for index, (start, end) in enumerate(timings):
            middle = (start + end) / 2
            left, right = max(start, middle - 4), min(end, middle + 4)
            clip = audio[int(left * 16000):int(right * 16000)]
            if clip.size < min_samples or float(np.sqrt(np.mean(clip ** 2))) < min_rms:
                continue
            if clip.size < 6400:
                clip = np.pad(clip, (0, 6400 - clip.size))
            vecs.append(embedding(clip, session))
            pos.append(index)
            if index % 5 == 0:
                notify(f"Auto Detect Speaker: {index + 1}/{len(timings)} subtitle lines analyzed…")
        return vecs, pos

    vectors, positions = _collect(6400, .003)
    if not vectors:
        vectors, positions = _collect(3200, .0005)
    if not vectors:
        raise SpeakerDetectionError("No clear speech found. Check the original audio, or turn off Auto Detect Speaker.")
    grouped = cluster_embeddings(vectors)
    speakers = [""] * len(timings)
    for index, speaker in zip(positions, grouped):
        speakers[index] = speaker
    # Inherit a nearby speaker for short cues; retain silence as unassigned.
    for index, (start, end) in enumerate(timings):
        if not speakers[index]:
            nearby = min(positions, key=lambda p: abs((timings[p][0] + timings[p][1]) / 2 - (start + end) / 2))
            if abs((timings[nearby][0] + timings[nearby][1]) / 2 - (start + end) / 2) <= 2:
                speakers[index] = speakers[nearby]
    cache.write_text(json.dumps(speakers), encoding="utf-8")
    notify(f"Auto Detect Speaker: {len(set(grouped))} speaker group(s) found. Review voice assignments in the table.")
    return speakers


def _detect_dialogue_speakers(texts, media_path, timings, progress_cb):
    indices = [index for index, text in enumerate(texts) if text.strip()]
    speakers = [""] * len(texts)
    if indices:
        detected = detect_speakers(media_path, [timings[index] for index in indices], progress_cb)
        for index, speaker in zip(indices, detected):
            speakers[index] = speaker
    return speakers


def detect_speaker_assignments(texts, selected_voice, media_path, timings, progress_cb=None):
    """Detect dialogue speakers and map each row to an assigned voice label."""
    from modules.voice_catalog import speaker_voices
    speakers = _detect_dialogue_speakers(texts, media_path, timings, progress_cb)
    voices = speaker_voices(selected_voice, speakers)
    if len(set(speakers) - {""}) > len(set(voices)) and progress_cb:
        progress_cb("This provider has fewer voices than detected speakers; some speakers share a voice.")
    return speakers, voices


def generate_detected_voices(texts, tts, selected_voice, speed, pitch, media_path, timings,
                             progress_cb=None, *, max_workers=8, speeds=None):
    from modules.voice_batch import generate_voice_batch
    speakers, voices = detect_speaker_assignments(texts, selected_voice, media_path, timings, progress_cb)
    kwargs = {"max_workers": max_workers, "voice_labels": voices}
    if speeds is not None:
        kwargs["speeds"] = speeds
    result = generate_voice_batch(texts, tts, selected_voice, speed, pitch, progress_cb, **kwargs)
    result.speakers = speakers
    return result


def generate_detected_single(texts, row, tts, selected_voice, speed, pitch, media_path, timings, progress_cb=None):
    from modules.voice_batch import generate_cached_voice
    speakers, voices = detect_speaker_assignments(texts, selected_voice, media_path, timings, progress_cb)
    result = generate_cached_voice(texts[row], tts, voices[row], speed, pitch, progress_cb)
    result.speaker_id = speakers[row]
    return result
