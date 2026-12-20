"""
database_manager.py
--------------------
Central SQLite persistence layer for Khmer AI Voice Studio.

Tables:
    projects            -> one row per "job" (video/audio/text project)
    translations         -> saved text translations (source -> khmer)
    audio_history         -> generated TTS audio files
    export_history         -> every file exported (txt/docx/pdf/mp3/wav/mp4)
    subtitles            -> subtitle line items belonging to a project
"""

import sqlite3
import os
import threading
from datetime import datetime
from typing import Optional


DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "database")
DB_PATH = os.path.join(DB_DIR, "app.db")


class DatabaseManager:
    """Thread-safe SQLite wrapper. One connection per thread via check_same_thread=False + lock."""

    def __init__(self, db_path: str = DB_PATH):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db_path = db_path
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    # ------------------------------------------------------------------ #
    # Schema
    # ------------------------------------------------------------------ #
    def _init_schema(self):
        with self._lock, self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    project_type TEXT NOT NULL,       -- text / voice / video / subtitle
                    source_path TEXT,
                    status TEXT DEFAULT 'pending',    -- pending/processing/done/failed
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS translations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER,
                    source_lang TEXT,
                    source_text TEXT,
                    khmer_text TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES projects(id)
                );

                CREATE TABLE IF NOT EXISTS audio_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER,
                    text TEXT,
                    voice TEXT,
                    speed REAL DEFAULT 1.0,
                    pitch REAL DEFAULT 0,
                    file_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES projects(id)
                );

                CREATE TABLE IF NOT EXISTS export_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER,
                    export_type TEXT,      -- txt/docx/pdf/mp3/wav/mp4/srt
                    file_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES projects(id)
                );

                CREATE TABLE IF NOT EXISTS subtitles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER,
                    line_index INTEGER,
                    start_time REAL,
                    end_time REAL,
                    source_text TEXT,
                    khmer_text TEXT,
                    voice TEXT,
                    emotion TEXT,
                    speed REAL DEFAULT 1.0,
                    audio_path TEXT,
                    status TEXT DEFAULT 'pending',
                    FOREIGN KEY(project_id) REFERENCES projects(id)
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );

                CREATE TABLE IF NOT EXISTS voice_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    sample_path TEXT NOT NULL,
                    gender TEXT DEFAULT 'neutral',
                    pitch_offset REAL DEFAULT 0.0,
                    speed_offset REAL DEFAULT 0.0,
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

            # Existing profiles remain local OpenVoice profiles after migration.
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(voice_profiles)")}
            for column, definition in (
                ("provider", "TEXT NOT NULL DEFAULT 'openvoice'"),
                ("kiri_voice_id", "TEXT NOT NULL DEFAULT ''"),
                ("base_engine", "TEXT NOT NULL DEFAULT 'edge-tts'"),
                ("reference_text", "TEXT NOT NULL DEFAULT ''"),
                ("seed_checkpoint", "TEXT NOT NULL DEFAULT ''"),
                ("voxpocket_checkpoint", "TEXT NOT NULL DEFAULT ''"),
            ):
                if column not in columns:
                    self.conn.execute(f"ALTER TABLE voice_profiles ADD COLUMN {column} {definition}")

    # ------------------------------------------------------------------ #
    # Projects
    # ------------------------------------------------------------------ #
    def create_project(self, name: str, project_type: str, source_path: Optional[str] = None) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO projects (name, project_type, source_path, status, created_at) "
                "VALUES (?, ?, ?, 'pending', ?)",
                (name, project_type, source_path, now),
            )
            return cur.lastrowid

    def update_project_status(self, project_id: int, status: str):
        with self._lock, self.conn:
            self.conn.execute("UPDATE projects SET status=? WHERE id=?", (status, project_id))

    def get_projects(self, limit: int = 200):
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM projects ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def delete_project(self, project_id: int):
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
            self.conn.execute("DELETE FROM translations WHERE project_id=?", (project_id,))
            self.conn.execute("DELETE FROM audio_history WHERE project_id=?", (project_id,))
            self.conn.execute("DELETE FROM export_history WHERE project_id=?", (project_id,))
            self.conn.execute("DELETE FROM subtitles WHERE project_id=?", (project_id,))

    # ------------------------------------------------------------------ #
    # Translations
    # ------------------------------------------------------------------ #
    def save_translation(self, source_lang: str, source_text: str, khmer_text: str,
                          project_id: Optional[int] = None) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO translations (project_id, source_lang, source_text, khmer_text, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (project_id, source_lang, source_text, khmer_text, now),
            )
            return cur.lastrowid

    def get_translations(self, search: str = "", limit: int = 500):
        with self._lock:
            if search:
                like = f"%{search}%"
                cur = self.conn.execute(
                    "SELECT * FROM translations WHERE source_text LIKE ? OR khmer_text LIKE ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (like, like, limit),
                )
            else:
                cur = self.conn.execute(
                    "SELECT * FROM translations ORDER BY created_at DESC LIMIT ?", (limit,)
                )
            return [dict(r) for r in cur.fetchall()]

    def delete_translation(self, translation_id: int):
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM translations WHERE id=?", (translation_id,))

    # ------------------------------------------------------------------ #
    # Audio history
    # ------------------------------------------------------------------ #
    def save_audio_record(self, text: str, voice: str, speed: float, pitch: float,
                           file_path: str, project_id: Optional[int] = None) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO audio_history (project_id, text, voice, speed, pitch, file_path, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, text, voice, speed, pitch, file_path, now),
            )
            return cur.lastrowid

    def get_audio_history(self, limit: int = 200):
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM audio_history ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------ #
    # Export history
    # ------------------------------------------------------------------ #
    def save_export_record(self, export_type: str, file_path: str,
                            project_id: Optional[int] = None) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO export_history (project_id, export_type, file_path, created_at) "
                "VALUES (?, ?, ?, ?)",
                (project_id, export_type, file_path, now),
            )
            return cur.lastrowid

    def get_export_history(self, limit: int = 200):
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM export_history ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------ #
    # Subtitles
    # ------------------------------------------------------------------ #
    def save_subtitle_line(self, project_id: int, line_index: int, start_time: float,
                            end_time: float, source_text: str, khmer_text: str = "",
                            voice: str = "", emotion: str = "Normal", speed: float = 1.0,
                            audio_path: str = "", status: str = "pending") -> int:
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO subtitles (project_id, line_index, start_time, end_time, source_text, "
                "khmer_text, voice, emotion, speed, audio_path, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (project_id, line_index, start_time, end_time, source_text, khmer_text,
                 voice, emotion, speed, audio_path, status),
            )
            return cur.lastrowid

    def update_subtitle_line(self, subtitle_id: int, **fields):
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        values = list(fields.values()) + [subtitle_id]
        with self._lock, self.conn:
            self.conn.execute(f"UPDATE subtitles SET {cols} WHERE id=?", values)

    def get_subtitles(self, project_id: int):
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM subtitles WHERE project_id=? ORDER BY line_index ASC", (project_id,)
            )
            return [dict(r) for r in cur.fetchall()]

    def clear_subtitles(self, project_id: int):
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM subtitles WHERE project_id=?", (project_id,))

    # ------------------------------------------------------------------ #
    # Dashboard stats
    # ------------------------------------------------------------------ #
    def get_stats(self) -> dict:
        with self._lock:
            total_projects = self.conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            total_translations = self.conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0]
            total_audio = self.conn.execute("SELECT COUNT(*) FROM audio_history").fetchone()[0]
            total_exports = self.conn.execute("SELECT COUNT(*) FROM export_history").fetchone()[0]
            return {
                "total_projects": total_projects,
                "total_translations": total_translations,
                "total_audio": total_audio,
                "total_exports": total_exports,
            }

    # ------------------------------------------------------------------ #
    # Voice Profiles (custom / cloned voices)
    # ------------------------------------------------------------------ #
    def save_voice_profile(self, name: str, sample_path: str,
                            gender: str = "neutral",
                            pitch_offset: float = 0.0,
                            speed_offset: float = 0.0,
                            notes: str = "", provider: str = "openvoice",
                            kiri_voice_id: str = "", base_engine: str = "edge-tts",
                            reference_text: str = "", seed_checkpoint: str = "",
                            voxpocket_checkpoint: str = "") -> int:
        if provider != "seed-vc":
            seed_checkpoint = ""
        if provider != "voxpocket":
            voxpocket_checkpoint = ""
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            cur = self.conn.execute(
                """INSERT INTO voice_profiles
                   (name, sample_path, gender, pitch_offset, speed_offset, notes, created_at, provider, kiri_voice_id, base_engine, reference_text, seed_checkpoint, voxpocket_checkpoint)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                     sample_path=excluded.sample_path,
                     gender=excluded.gender,
                     pitch_offset=excluded.pitch_offset,
                     speed_offset=excluded.speed_offset,
                     notes=excluded.notes,
                     created_at=excluded.created_at,
                     provider=excluded.provider,
                     kiri_voice_id=excluded.kiri_voice_id,
                     base_engine=excluded.base_engine,
                     reference_text=excluded.reference_text,
                     seed_checkpoint=excluded.seed_checkpoint,
                     voxpocket_checkpoint=excluded.voxpocket_checkpoint""",
                (name, sample_path, gender, pitch_offset, speed_offset, notes, now, provider, kiri_voice_id, base_engine, reference_text, seed_checkpoint, voxpocket_checkpoint),
            )
            return cur.lastrowid

    def get_voice_profiles(self) -> list:
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM voice_profiles ORDER BY created_at DESC"
            )
            return [dict(r) for r in cur.fetchall()]

    def get_voice_profile(self, name: str) -> Optional[dict]:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM voice_profiles WHERE name=?", (name,)
            ).fetchone()
            return dict(row) if row else None

    def delete_voice_profile(self, name: str):
        with self._lock, self.conn:
            self.conn.execute(
                "DELETE FROM voice_profiles WHERE name=?", (name,)
            )

    # ------------------------------------------------------------------ #
    def close(self):
        with self._lock:
            self.conn.close()

    # ------------------------------------------------------------------ #
    # App settings (key/value store)
    # ------------------------------------------------------------------ #
    def save_setting(self, key: str, value: str):
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM app_settings WHERE key=?", (key,)
            ).fetchone()
            return row[0] if row else default


# Singleton instance used across the whole application
db = DatabaseManager()
