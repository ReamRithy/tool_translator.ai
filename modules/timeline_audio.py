"""Non-destructive sound clips and the audio mix shared by preview and export."""

from dataclasses import asdict, dataclass, replace
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import uuid


class TimelineAudioError(ValueError):
    pass


@dataclass
class SoundClip:
    source: str
    source_duration: float
    start: float = 0
    source_in: float = 0
    source_out: float | None = None
    volume: float = 1
    speed: float = 1
    fade_in: float = 0
    fade_out: float = 0
    track: int = 0
    muted: bool = False
    id: str = ""

    def __post_init__(self):
        if self.source_out is None:
            self.source_out = self.source_duration
        if not self.id:
            self.id = uuid.uuid4().hex
        self.validate()

    @property
    def duration(self):
        return (self.source_out - self.source_in) / self.speed

    @property
    def end(self):
        return self.start + self.duration

    def validate(self):
        values = (self.source_duration, self.start, self.source_in, self.source_out,
                  self.volume, self.speed, self.fade_in, self.fade_out)
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
            raise TimelineAudioError("Clip values must be finite numbers.")
        if not self.source or self.source_duration <= 0 or self.start < 0:
            raise TimelineAudioError("Choose an audio file and a valid start time.")
        if not 0 <= self.source_in < self.source_out <= self.source_duration + .001:
            raise TimelineAudioError("The trim must stay inside the audio file.")
        if not .25 <= self.speed <= 4 or not 0 <= self.volume <= 1:
            raise TimelineAudioError("Speed must be 0.25–4× and volume 0–100%.")
        if min(self.fade_in, self.fade_out) < 0 or max(self.fade_in, self.fade_out) > self.duration + .001:
            raise TimelineAudioError("Fades must fit inside the clip.")
        if type(self.track) is not int or not 0 <= self.track < 16:
            raise TimelineAudioError("Choose a sound track between 1 and 16.")
        return self

    def split(self, position):
        if not self.start + .02 < position < self.end - .02:
            raise TimelineAudioError("Move the playhead inside the selected clip to split it.")
        source_cut = self.source_in + (position - self.start) * self.speed
        left = replace(self, source_out=source_cut, fade_out=0,
                       fade_in=min(self.fade_in, position - self.start))
        right = replace(self, id=uuid.uuid4().hex, start=position, source_in=source_cut,
                        fade_in=0, fade_out=min(self.fade_out, self.end - position))
        return left, right

    def gain_at(self, position):
        if self.muted or not self.start <= position < self.end:
            return 0
        gain = self.volume
        if self.fade_in:
            gain *= min(1, (position - self.start) / self.fade_in)
        if self.fade_out:
            gain *= min(1, (self.end - position) / self.fade_out)
        return max(0, gain)


def validated_clips(clips):
    result = [replace(clip) if isinstance(clip, SoundClip) else SoundClip(**clip) for clip in (clips or [])]
    for clip in result:
        clip.validate()
    if len({clip.id for clip in result}) != len(result):
        raise TimelineAudioError("Sound clip IDs must be unique.")
    return result


def save_timeline(path, clips):
    destination = Path(path).resolve()
    payload = {"version": 1, "sound_clips": []}
    for clip in validated_clips(clips):
        data = asdict(clip)
        data["source"] = os.path.relpath(os.path.abspath(clip.source), destination.parent)
        payload["sound_clips"].append(data)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", dir=destination.parent,
                                     encoding="utf-8", delete=False) as file:
        temporary = file.name
        json.dump(payload, file, ensure_ascii=False, indent=2)
    try:
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_timeline(path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if payload.get("version") != 1 or not isinstance(payload.get("sound_clips"), list):
            raise TimelineAudioError("This is not a supported sound timeline file.")
        clips = []
        for data in payload["sound_clips"]:
            data = dict(data)
            data["source"] = str((Path(path).resolve().parent / data["source"]).resolve())
            clips.append(SoundClip(**data))
        return validated_clips(clips)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise TimelineAudioError(f"Could not open sound timeline: {exc}") from exc


def _run(ffmpeg, arguments):
    try:
        return subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                               *map(str, arguments)], check=True, capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", b"").decode(errors="replace")[-1200:]
        raise TimelineAudioError("Could not mix timeline audio. " + (detail or str(exc))) from exc


def media_has_audio(ffmpeg, source):
    try:
        _run(ffmpeg, ["-i", source, "-map", "0:a:0", "-t", "0.01", "-f", "null", "-"])
        return True
    except TimelineAudioError:
        return False


def render_sound_mix(ffmpeg, clips, duration, output, base_audio=None, progress_cb=None):
    """Mix trimmed, retimed clips at absolute timeline positions, with no auto gain."""
    clips = [c for c in validated_clips(clips) if not c.muted and c.volume > 0]
    if not math.isfinite(duration) or duration <= 0:
        raise TimelineAudioError("The timeline duration must be positive.")
    output = Path(output).resolve()
    for source in [base_audio, *(c.source for c in clips)]:
        if source and Path(source).resolve() == output:
            raise TimelineAudioError("Choose an output different from the source audio.")
        if source and not Path(source).is_file():
            raise TimelineAudioError(f"Audio file is missing: {source}")
    inputs = ["-i", base_audio] if base_audio else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    for clip in clips:
        inputs.extend(["-i", clip.source])
    graph = [f"[0:a:0]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={duration:.9f}[base]"]
    labels = ["[base]"]
    for index, clip in enumerate(clips, 1):
        tempo = clip.speed
        speeds = []
        while tempo > 2:
            speeds.append("atempo=2")
            tempo /= 2
        while tempo < .5:
            speeds.append("atempo=0.5")
            tempo /= .5
        speeds.append(f"atempo={tempo:.9f}")
        filters = [f"atrim=start={clip.source_in:.9f}:end={clip.source_out:.9f}",
                   "asetpts=PTS-STARTPTS", *speeds, "aresample=48000",
                   "aformat=channel_layouts=stereo", f"volume={clip.volume:.9f}"]
        if clip.fade_in:
            filters.append(f"afade=t=in:st=0:d={clip.fade_in:.9f}")
        if clip.fade_out:
            filters.append(f"afade=t=out:st={max(0, clip.duration - clip.fade_out):.9f}:d={clip.fade_out:.9f}")
        filters.append(f"adelay={round(clip.start * 48000)}S:all=1")
        graph.append(f"[{index}:a:0]" + ",".join(filters) + f"[clip{index}]")
        labels.append(f"[clip{index}]")
    graph.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,"
                 f"alimiter=limit=0.98:level=0:latency=1,atrim=duration={duration:.9f}[mixed]")
    output.parent.mkdir(parents=True, exist_ok=True)
    if progress_cb:
        progress_cb(f"Mixing {len(clips)} timeline sound clips…")
    with tempfile.TemporaryDirectory(prefix="sound_mix_", dir=output.parent) as temp:
        complete = Path(temp) / "complete.wav"
        _run(ffmpeg, [*inputs, "-filter_complex", ";".join(graph), "-map", "[mixed]",
                      "-ar", "48000", "-c:a", "pcm_s16le", "-t", f"{duration:.9f}", complete])
        os.replace(complete, output)
    return str(output)
