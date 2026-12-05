"""Reconvert an isolated, timed narration and mix it into a copy of a video.

Requires a clean narration track, rather than converting music/effects as speech.
All recording and model inference stays local. Original files are preserved.
"""

import argparse
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules.seed_voice import seed_voice_cloner
from modules.video_processor import VideoProcessor
from modules.voice_remaster import master_narration, mix_narration, replace_video_audio


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", required=True)
    parser.add_argument("--voice-track", required=True, help="Isolated narration aligned with the video")
    parser.add_argument("--reference", required=True)
    parser.add_argument("--background", help="Already separated music/effects, aligned with the video")
    parser.add_argument("--background-volume", type=float, default=.45)
    parser.add_argument("--out", required=True)
    options = parser.parse_args()
    output = Path(options.out).resolve()
    sources = [Path(p).resolve() for p in (options.video,options.voice_track,options.reference,options.background) if p]
    if output in sources:
        parser.error("Output must differ from every input file.")
    if not all(path.is_file() for path in sources):
        parser.error("An input file is missing.")
    vp = VideoProcessor()
    duration = vp.get_duration(options.video)
    if abs(vp.get_duration(options.voice_track)-duration) > .05:
        parser.error("The isolated voice track must match the complete video duration.")
    output.parent.mkdir(parents=True, exist_ok=True)
    def progress(message):
        print(message, flush=True)
    with tempfile.TemporaryDirectory(prefix="improve_dub_", dir=output.parent) as directory:
        directory = Path(directory)
        converted = directory/"converted.wav"
        try:
            seed_voice_cloner.convert(options.voice_track,options.reference,converted,progress)
        finally:
            seed_voice_cloner.close()
        if abs(vp.get_duration(str(converted))-duration) > .03:
            raise RuntimeError("Converted narration did not preserve the complete timing.")
        mastered = directory/"mastered.wav"
        mixed = directory/"mixed.wav"
        master_narration(vp.ffmpeg,converted,mastered,progress)
        mix_narration(vp.ffmpeg,mastered,options.background,mixed,duration,options.background_volume,progress)
        replace_video_audio(vp.ffmpeg,options.video,mixed,output,duration,progress)
    progress("Completed: " + str(output))


if __name__ == "__main__":
    main()
