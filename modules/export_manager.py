"""
export_manager.py
------------------
Handles exporting translated text / subtitles to TXT, DOCX, PDF and copying
finished audio/video into the exports/ folder, logging every export into
the database.
"""

import os
import shutil
import uuid
from typing import List, Optional

from modules.database_manager import db

try:
    from docx import Document
    from docx.shared import Pt
    _HAS_DOCX = True
except ImportError:
    _HAS_DOCX = False

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    _HAS_REPORTLAB = True
except ImportError:
    _HAS_REPORTLAB = False


EXPORT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "exports")


class ExportManagerError(Exception):
    pass


class ExportManager:
    def __init__(self):
        os.makedirs(EXPORT_DIR, exist_ok=True)

    # ------------------------------------------------------------------ #
    def export_txt(self, text: str, filename: Optional[str] = None,
                    project_id: Optional[int] = None) -> str:
        filename = filename or f"export_{uuid.uuid4().hex[:8]}.txt"
        path = os.path.join(EXPORT_DIR, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        db.save_export_record("txt", path, project_id)
        return path

    # ------------------------------------------------------------------ #
    def export_docx(self, original_text: str, khmer_text: str, filename: Optional[str] = None,
                     project_id: Optional[int] = None) -> str:
        if not _HAS_DOCX:
            raise ExportManagerError("python-docx not installed. Run: pip install python-docx")

        filename = filename or f"export_{uuid.uuid4().hex[:8]}.docx"
        path = os.path.join(EXPORT_DIR, filename)

        doc = Document()
        doc.add_heading("Khmer AI Voice Studio - Translation Export", level=1)

        doc.add_heading("Original Text", level=2)
        p1 = doc.add_paragraph(original_text)
        p1.style.font.size = Pt(11)

        doc.add_heading("Khmer Translation", level=2)
        p2 = doc.add_paragraph(khmer_text)
        p2.style.font.size = Pt(12)

        doc.save(path)
        db.save_export_record("docx", path, project_id)
        return path

    # ------------------------------------------------------------------ #
    def export_pdf(self, original_text: str, khmer_text: str, filename: Optional[str] = None,
                    project_id: Optional[int] = None, khmer_font_path: Optional[str] = None) -> str:
        if not _HAS_REPORTLAB:
            raise ExportManagerError("reportlab not installed. Run: pip install reportlab")

        filename = filename or f"export_{uuid.uuid4().hex[:8]}.pdf"
        path = os.path.join(EXPORT_DIR, filename)

        c = canvas.Canvas(path, pagesize=A4)
        width, height = A4

        # Register a Khmer-capable Unicode font if one was supplied; otherwise
        # PDF will show placeholder boxes for Khmer glyphs (reportlab's base
        # fonts don't include Khmer script by default).
        font_name = "Helvetica"
        if khmer_font_path and os.path.exists(khmer_font_path):
            try:
                pdfmetrics.registerFont(TTFont("KhmerFont", khmer_font_path))
                font_name = "KhmerFont"
            except Exception:
                pass

        y = height - 60
        c.setFont(font_name, 14)
        c.drawString(50, y, "Khmer AI Voice Studio - Translation Export")
        y -= 40

        c.setFont(font_name, 11)
        c.drawString(50, y, "Original Text:")
        y -= 20
        for line in self._wrap_text(original_text, 90):
            c.drawString(60, y, line)
            y -= 16
            if y < 60:
                c.showPage()
                c.setFont(font_name, 11)
                y = height - 60

        y -= 20
        c.drawString(50, y, "Khmer Translation:")
        y -= 20
        for line in self._wrap_text(khmer_text, 90):
            c.drawString(60, y, line)
            y -= 16
            if y < 60:
                c.showPage()
                c.setFont(font_name, 11)
                y = height - 60

        c.save()
        db.save_export_record("pdf", path, project_id)
        return path

    # ------------------------------------------------------------------ #
    def export_media(self, source_path: str, export_type: str,
                      project_id: Optional[int] = None) -> str:
        """Copy a finished audio/video file into the exports folder and log it."""
        filename = f"{export_type}_{uuid.uuid4().hex[:8]}{os.path.splitext(source_path)[1]}"
        dest = os.path.join(EXPORT_DIR, filename)
        shutil.copy2(source_path, dest)
        db.save_export_record(export_type, dest, project_id)
        return dest

    # ------------------------------------------------------------------ #
    @staticmethod
    def _wrap_text(text: str, max_chars: int) -> List[str]:
        lines = []
        for paragraph in (text or "").split("\n"):
            words = paragraph.split(" ")
            current = ""
            for w in words:
                if len(current) + len(w) + 1 > max_chars:
                    lines.append(current)
                    current = w
                else:
                    current = f"{current} {w}".strip()
            lines.append(current)
        return lines or [""]
