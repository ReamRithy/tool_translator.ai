"""
dashboard.py
------------
Landing page: KPI stat cards + recent projects table + quick actions.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QHeaderView, QFrame, QPushButton
)

from modules.database_manager import db
from ui.widgets import StatCard


class DashboardPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("Dashboard")
        title.setProperty("class", "pageTitle")
        subtitle = QLabel("Overview of your Khmer AI Voice Studio activity")
        subtitle.setProperty("class", "pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # ---- KPI cards ----
        cards_row = QHBoxLayout()
        cards_row.setSpacing(14)
        self.card_projects = StatCard("Total Projects", "0")
        self.card_translations = StatCard("Translations", "0")
        self.card_audio = StatCard("Voices Generated", "0")
        self.card_exports = StatCard("Exports", "0")
        for c in (self.card_projects, self.card_translations, self.card_audio, self.card_exports):
            cards_row.addWidget(c)
        layout.addLayout(cards_row)

        # ---- Recent projects table ----
        recent_label = QLabel("Recent Projects")
        recent_label.setProperty("class", "cardTitle")
        layout.addWidget(recent_label)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["ID", "Name", "Type", "Status", "Created"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, stretch=1)

        refresh_row = QHBoxLayout()
        refresh_row.addStretch()
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setProperty("class", "secondaryBtn")
        self.btn_refresh.clicked.connect(self.refresh)
        refresh_row.addWidget(self.btn_refresh)
        layout.addLayout(refresh_row)

        self.refresh()

    # ------------------------------------------------------------------ #
    def refresh(self):
        stats = db.get_stats()
        self.card_projects.set_value(stats["total_projects"])
        self.card_translations.set_value(stats["total_translations"])
        self.card_audio.set_value(stats["total_audio"])
        self.card_exports.set_value(stats["total_exports"])

        projects = db.get_projects(limit=50)
        self.table.setRowCount(len(projects))
        for row, p in enumerate(projects):
            self.table.setItem(row, 0, QTableWidgetItem(str(p["id"])))
            self.table.setItem(row, 1, QTableWidgetItem(p["name"]))
            self.table.setItem(row, 2, QTableWidgetItem(p["project_type"]))
            self.table.setItem(row, 3, QTableWidgetItem(p["status"]))
            self.table.setItem(row, 4, QTableWidgetItem(p["created_at"]))

    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)
