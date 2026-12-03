"""
main.py
-------
Khmer AI Voice Studio - Application Entry Point.

Run with:
    python main.py
"""

import sys
import os

# Make sure `modules` and `ui` packages are importable regardless of cwd.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon

from ui.main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Khmer AI Voice Studio")
    app.setOrganizationName("KhmerAIVoiceStudio")

    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icons", "app_icon.png")
    if not os.path.exists(icon_path):
        icon_path = os.path.splitext(icon_path)[0] + ".svg"
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    window = MainWindow()
    window.showMaximized()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
