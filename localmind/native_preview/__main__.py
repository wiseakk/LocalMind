"""Start the PySide6 + Qt Quick window."""

from pathlib import Path
import sys

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

from .controller import ChatController


def create_engine(controller):
    QQuickStyle.setStyle("Fusion")
    engine = QQmlApplicationEngine()
    # Tear down bindings while their Python controller is still alive.
    QGuiApplication.instance().aboutToQuit.connect(engine.deleteLater)
    engine.setInitialProperties({"chat": controller})
    engine.load(QUrl.fromLocalFile(str(Path(__file__).with_name("Main.qml"))))
    return engine


def main():
    app = QGuiApplication(sys.argv)
    app.setApplicationName("LocalMind Native Preview")
    controller = ChatController()
    app.aboutToQuit.connect(controller.close)
    engine = create_engine(controller)
    if not engine.rootObjects():
        controller.close()
        return 1
    controller.refreshModels()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
