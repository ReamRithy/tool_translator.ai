"""Audition sound clips in sync with the studio's video transport."""

import os

from PyQt6.QtCore import QObject, QTimer, QUrl
from PyQt6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer


class TimelineAudioPlayer(QObject):
    def __init__(self, timeline):
        super().__init__(timeline)
        self.timeline = timeline
        self.voices = {}
        self.baked_sources = set()
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.sync)
        timeline.player.positionChanged.connect(self.sync)
        timeline.player.playbackStateChanged.connect(self.sync)
        timeline.player.sourceChanged.connect(self.sync)
        timeline.page.audio_output.mutedChanged.connect(self.sync)

    def sync_device(self):
        default_device = QMediaDevices.defaultAudioOutput()
        if default_device.isNull():
            return
        for _, output, _ in self.voices.values():
            if output.device() != default_device:
                output.setDevice(default_device)

    def rebuild(self):
        active = {clip.id for clip in self.timeline.sound_clips}
        for key in list(self.voices):
            if key not in active:
                player, output, source = self.voices.pop(key)
                player.stop()
                player.deleteLater()
                output.deleteLater()
        if active:
            self.timer.start()
        else:
            self.timer.stop()
        self.sync()

    def mark_baked(self, path):
        self.baked_sources.add(os.path.abspath(path))
        self.sync()

    def sync(self, *_):
        master = self.timeline.player
        position = master.position() / 1000
        baked = os.path.abspath(master.source().toLocalFile()) in self.baked_sources
        playing = master.playbackState() == QMediaPlayer.PlaybackState.PlayingState and not baked
        muted = self.timeline.page.audio_output.isMuted()
        for clip in self.timeline.sound_clips:
            if not os.path.isfile(clip.source):
                continue
            inside = clip.start <= position < clip.end
            if clip.id not in self.voices:
                if not inside or not playing or clip.muted:
                    continue
                default_device = QMediaDevices.defaultAudioOutput()
                output = QAudioOutput(default_device, self) if not default_device.isNull() else QAudioOutput(self)
                player = QMediaPlayer(self)
                player.setAudioOutput(output)
                if hasattr(player, "setPitchCompensation"):
                    player.setPitchCompensation(True)
                self.voices[clip.id] = (player, output, clip.source)
                player.errorOccurred.connect(lambda _, message: self.timeline.page.log("Sound preview error: " + message))
                player.setSource(QUrl.fromLocalFile(os.path.abspath(clip.source)))
            player, output, source = self.voices[clip.id]
            if source != clip.source:
                player.setSource(QUrl.fromLocalFile(os.path.abspath(clip.source)))
                self.voices[clip.id] = (player, output, clip.source)
            if player.error() != QMediaPlayer.Error.NoError:
                continue
            output.setVolume(0 if muted else clip.gain_at(position))
            if not playing or not inside or clip.muted:
                player.pause()
                continue
            wanted = round((clip.source_in + (position - clip.start) * clip.speed) * 1000)
            player.setPlaybackRate(clip.speed)
            if abs(player.position() - wanted) > 100 or not player.isPlaying():
                player.setPosition(wanted)
            if not player.isPlaying():
                player.play()

    def stop(self):
        self.timer.stop()
        for player, _, _ in self.voices.values():
            player.stop()
