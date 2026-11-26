"""Native folder picker. No path input from HTTP or a model."""
import json

from PySide6.QtWidgets import QApplication, QFileDialog


def main():
    app = QApplication([])
    path = QFileDialog.getExistingDirectory(None, 'LocalMind — разрешить чтение выбранной папки')
    print(json.dumps(path or None))
    app.quit()


if __name__ == '__main__':
    main()
