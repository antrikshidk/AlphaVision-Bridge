from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from core.studio_config import DEFAULT_CONFIG_PATH, load_studio_config
from ui.launcher import AlphaVisionStudioWindow, CYBERPUNK_QSS
from ui.setup_wizard import SetupWizardDialog


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(CYBERPUNK_QSS)

    needs_wizard = not DEFAULT_CONFIG_PATH.exists()
    if not needs_wizard:
        cfg = load_studio_config()
        needs_wizard = not cfg.setup_complete

    if needs_wizard:
        wiz = SetupWizardDialog()
        if not wiz.exec():
            return 0

    win = AlphaVisionStudioWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
