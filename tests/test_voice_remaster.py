"""Real FFmpeg checks for narration mastering, ducking and picture preservation."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import wave

import numpy as np

from modules.video_processor import VideoProcessor, VideoProcessorError, _run
from modules.voice_remaster import master_narration, mix_narration, replace_video_audio

RATE = 48000


def write(path, samples):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(np.rint(samples*32767).astype("<i2").tobytes())


def read(path):
    with wave.open(str(path)) as audio:
        data = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").reshape(-1,audio.getnchannels())
        return data.mean(axis=1)/32768, audio.getframerate()


class NarrationMasterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vp = VideoProcessor()
        axis = np.arange(4*RATE)/RATE
        self.voice = self.root/"voice.wav"
        self.background = self.root/"bed.wav"
        samples = .04*np.sin(2*np.pi*440*axis)
        samples[2*RATE:] = 0
        write(self.voice,samples)
        write(self.background,.12*np.sin(2*np.pi*880*axis))

    def tearDown(self):
        self.temp.cleanup()

    def test_mastering_keeps_duration_and_pitch_and_targets_consistent_loudness(self):
        output = self.root/"mastered.wav"
        master_narration(self.vp.ffmpeg,self.voice,output)
        samples, rate = read(output)
        self.assertEqual(rate,RATE)
        self.assertEqual(len(samples),4*RATE)
        axis = np.fft.rfftfreq(RATE,1/RATE)
        self.assertAlmostEqual(axis[np.argmax(abs(np.fft.rfft(samples[:RATE])))],440,delta=1)
        result = subprocess.run([self.vp.ffmpeg,"-hide_banner","-i",str(output),"-af",
                                 "loudnorm=I=-16:TP=-1.5:LRA=7:print_format=json","-f","null","-"],capture_output=True)
        log = result.stderr.decode(errors="replace")
        stats = json.loads(log[log.rfind("{"):log.rfind("}")+1])
        self.assertAlmostEqual(float(stats["input_i"]),-16,delta=.5)

    def test_background_is_ducked_during_speech_and_recovers_during_gap(self):
        mastered = self.root/"mastered.wav"
        master_narration(self.vp.ffmpeg,self.voice,mastered)
        output = self.root/"mix.wav"
        mix_narration(self.vp.ffmpeg,mastered,self.background,output,4,background_volume=.5)
        samples, _ = read(output)
        self.assertEqual(len(samples),4*RATE)
        def amplitude(frequency,start,end):
            window = samples[round(start*RATE):round(end*RATE)]
            return 2*abs(np.sum(window*np.exp(-2j*np.pi*frequency*np.arange(len(window))/RATE)))/len(window)
        self.assertGreater(amplitude(440,.5,1.5),.05)
        self.assertLess(amplitude(880,.5,1.5),amplitude(880,3,3.5)*.6)
        # FFmpeg's mono-to-stereo matrix preserves power with -3 dB per channel.
        self.assertAlmostEqual(amplitude(880,3,3.5),.06/np.sqrt(2),delta=.006)
        self.assertLessEqual(float(np.max(np.abs(samples))),.891)

    def test_silent_narration_does_not_replace_previous_master(self):
        silence = self.root/"silent.wav"
        write(silence,np.zeros(4*RATE))
        previous = self.root/"previous.wav"
        previous.write_bytes(b"previous complete audio")
        with self.assertRaisesRegex(VideoProcessorError,"silent"):
            master_narration(self.vp.ffmpeg,silence,previous)
        self.assertEqual(previous.read_bytes(),b"previous complete audio")

    def test_repaired_video_keeps_picture_and_complete_duration(self):
        source = self.root/"source.mp4"
        _run([self.vp.ffmpeg,"-nostdin","-y","-f","lavfi","-i","color=c=blue:s=160x90:r=10",
              "-i",str(self.voice),"-t","4","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac",str(source)])
        output = self.root/"repaired.mp4"
        replace_video_audio(self.vp.ffmpeg,source,self.background,output,4)
        def video_hash(path):
            return subprocess.run([self.vp.ffmpeg,"-v","error","-i",str(path),"-map","0:v:0",
                                   "-c:v","copy","-f","hash","-hash","sha256","-"],capture_output=True,check=True).stdout
        self.assertEqual(video_hash(source),video_hash(output))
        self.assertAlmostEqual(self.vp.get_duration(str(output)),4,delta=.03)
        original = source.read_bytes()
        with self.assertRaisesRegex(VideoProcessorError,"different"):
            replace_video_audio(self.vp.ffmpeg,source,self.background,source,4)
        self.assertEqual(source.read_bytes(),original)


if __name__ == "__main__":
    unittest.main()
