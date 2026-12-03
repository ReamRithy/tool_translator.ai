"""
worker.py
---------
Generic QThread wrapper so speech-to-text, translation, TTS and ffmpeg
operations never freeze the PyQt6 UI. Emits progress strings (for the log
console), a result on success, and an error message on failure.
"""

import traceback
import inspect
import functools
import re
from PyQt6.QtCore import QThread, pyqtSignal


def error_summary(message):
    """Keep tracebacks in details; show the final exception's instructions."""
    message = message.strip()
    if "Traceback (most recent call last):" not in message:
        return message
    lines = message.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        match = re.match(r"^[\w.]+:\s*(.*)$", lines[index])
        if match:
            return "\n".join([match.group(1), *lines[index + 1:]]).strip()
    return "The operation failed. Open Show Details for more information."


class Worker(QThread):
    progress    = pyqtSignal(str)
    finished_ok = pyqtSignal(object)
    failed      = pyqtSignal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn     = fn
        self.args   = args
        self.kwargs = kwargs

    # ------------------------------------------------------------------ #
    @staticmethod
    def _accepts_progress_cb(fn) -> bool:
        """
        Return True only when the REAL underlying function declares a
        'progress_cb' parameter AND it is not already supplied by the caller.

        Unwraps functools.partial layers before inspecting so both plain
        functions and bound methods work correctly.
        """
        # Unwrap partial wrappers
        real_fn = fn
        while isinstance(real_fn, functools.partial):
            real_fn = real_fn.func

        # Bound method → get the underlying function
        real_fn = getattr(real_fn, "__func__", real_fn)

        try:
            sig = inspect.signature(real_fn)
        except (ValueError, TypeError):
            return False

        return "progress_cb" in sig.parameters

    # ------------------------------------------------------------------ #
    def run(self):
        try:
            kwargs = dict(self.kwargs)

            # Only auto-inject progress_cb when the function actually accepts
            # it AND the caller hasn't already provided one.
            if "progress_cb" not in kwargs and self._accepts_progress_cb(self.fn):
                kwargs["progress_cb"] = self.progress.emit

            result = self.fn(*self.args, **kwargs)
            self.finished_ok.emit(result)

        except Exception:
            self.failed.emit(traceback.format_exc())
