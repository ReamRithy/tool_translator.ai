"""Per-video glossary & TTS pronunciation dictionary editor dialog."""

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from modules.subtitle_quality import ProjectTerminology


def _dict_to_lines(mapping: dict[str, str]) -> str:
    return "\n".join(f"{k} = {v}" for k, v in mapping.items() if k)


def _lines_to_dict(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if k and v:
            out[k] = v
    return out


class TerminologyDialog(QDialog):
    """Edit per-video Glossary, TTS Pronunciation overrides, and safe tempo cap."""

    def __init__(self, terminology: ProjectTerminology, extract_fn=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Glossary & TTS Pronunciation (ប្រចាំវីដេអូ)")
        self.resize(560, 500)
        self._extract_fn = extract_fn

        layout = QVBoxLayout(self)

        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("<b>1. Glossary ឈ្មោះ & ពាក្យបច្ចេកទេស</b> (source = ខ្មែរ):"))
        if callable(extract_fn):
            btn_extract = QPushButton("✨ ស្រង់ពាក្យស្វ័យប្រវត្តិ")
            btn_extract.clicked.connect(self._on_extract)
            top_row.addWidget(btn_extract)
        layout.addLayout(top_row)

        self.glossary_edit = QTextEdit()
        self.glossary_edit.setPlaceholderText("ឧ. HIMARS = ហៃម៉ាស\n李明 = លី មីង")
        self.glossary_edit.setPlainText(_dict_to_lines(terminology.glossary))
        layout.addWidget(self.glossary_edit, 1)

        layout.addWidget(QLabel("<b>2. ការកែសូរសព្ទអាន TTS</b> (ពាក្យក្នុង Subtitle = ពាក្យឱ្យ TTS អាន; មិនប៉ះអក្សរលើអេក្រង់):"))
        self.pron_edit = QTextEdit()
        self.pron_edit.setPlaceholderText("ឧ. AI = អេ អាយ\nCOVID = កូវីដ")
        self.pron_edit.setPlainText(_dict_to_lines(terminology.pronunciation_map))
        layout.addWidget(self.pron_edit, 1)

        tempo_row = QHBoxLayout()
        tempo_row.addWidget(QLabel("កម្រិតល្បឿនបង្កើនពេលឈុតគោលដៅ (Auto-Fit Max Tempo):"))
        self.tempo_spin = QDoubleSpinBox()
        self.tempo_spin.setRange(1.00, 2.50)
        self.tempo_spin.setSingleStep(0.05)
        self.tempo_spin.setSuffix("×")
        self.tempo_spin.setValue(float(terminology.safe_max_tempo))
        tempo_row.addWidget(self.tempo_spin)
        tempo_row.addStretch(1)
        layout.addLayout(tempo_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_extract(self):
        if not callable(self._extract_fn):
            return
        extracted = self._extract_fn() or {}
        merged = dict(extracted)
        merged.update(_lines_to_dict(self.glossary_edit.toPlainText()))
        self.glossary_edit.setPlainText(_dict_to_lines(merged))

    def result_terminology(self) -> ProjectTerminology:
        return ProjectTerminology(
            glossary=_lines_to_dict(self.glossary_edit.toPlainText()),
            pronunciation_map=_lines_to_dict(self.pron_edit.toPlainText()),
            safe_max_tempo=round(float(self.tempo_spin.value()), 2),
        )
