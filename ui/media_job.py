"""A cancellable FFmpeg process whose Qt slots follow its owner's lifetime."""

from PyQt6.QtCore import QObject, QProcess, QTimer, pyqtSignal, pyqtSlot


class MediaJob(QObject):
    completed = pyqtSignal(object)

    def __init__(self, parent, kind, source, **metadata):
        super().__init__(parent)
        self.kind, self.source, self.metadata = kind, source, metadata
        self.process = QProcess(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.process.kill)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self._done = False
        self._cancelled = False

    def start(self, program, arguments, timeout=60000):
        self.timer.start(timeout)
        self.process.start(program, arguments)

    @pyqtSlot(int, QProcess.ExitStatus)
    def _finished(self, code, status):
        if self._done:
            return
        self._done = True
        self.timer.stop()
        if not self._cancelled:
            self.completed.emit((bytes(self.process.readAllStandardOutput()),
                                 bytes(self.process.readAllStandardError()), code))

    @pyqtSlot(QProcess.ProcessError)
    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def cancel(self):
        self._cancelled = True
        self.timer.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
