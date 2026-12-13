import json
from threading import Event
from time import monotonic

import httpx
import pytest

from localmind.native_preview.chat import CoreChat


def test_preview_reuses_core_ollama_stream(monkeypatch):
    client = httpx.Client
    request_paths = []

    def respond(request):
        request_paths.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": "preview:local", "size": 20},
                {"name": "preview:cloud", "size": 20, "remote_host": "example.invalid"},
                {"name": "preview:embed", "size": 20},
            ]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/show":
            name = json.loads(request.content)["model"]
            capabilities = ["embedding"] if name == "preview:embed" else ["completion"]
            return httpx.Response(200, json={"capabilities": capabilities})

        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["model"] == "preview:local" and body["tools"] == []
        assert body["messages"][-1] == {"role": "user", "content": "Привет"}
        assert body["messages"][-2]["content"] == "Ранее в диалоге"
        events = [
            {"message": {"content": '{"answer":"Начало ответа, достаточно длинное для первой порции текста.'}},
            {"message": {"content": ' Готово."}'}, "done": True},
        ]
        return httpx.Response(200, text="\n".join(map(json.dumps, events)))

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(
        transport=httpx.MockTransport(respond), **kwargs))
    core = CoreChat()
    names, _default = core.models()
    assert names == ["preview:local"]
    deltas = []
    history = [{"role": "assistant", "content": "Ранее в диалоге"}]
    answer = core.stream("Привет", history, names[0], Event(), deltas.append)
    assert len(deltas) == 2 and "".join(deltas) == answer
    assert answer.endswith("Готово.")
    assert request_paths.count("/api/chat") == 1


@pytest.fixture
def qt(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("QT_QUICK_BACKEND", "software")
    app = QGuiApplication.instance() or QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app, QTest


def wait_for(qt, condition):
    _, test = qt
    deadline = monotonic() + 4
    while not condition():
        assert monotonic() < deadline, "Qt did not receive the expected update"
        test.qWait(5)


def test_native_qml_sends_streams_cancels_and_recovers(qt):
    from PySide6.QtCore import Qt
    from PySide6.QtQuick import QQuickItem

    from localmind.native_preview.__main__ import create_engine
    from localmind.native_preview.chat import ChatError
    from localmind.native_preview.controller import ChatController

    class ScriptedCore:
        calls = 0

        def models(self):
            return ["one:local", "two:local"], "one:local"

        def stream(self, text, history, model, stop, on_delta):
            self.calls += 1
            if self.calls == 1:
                assert model == "two:local" and text == "Первый вопрос"
                on_delta("Видимая часть")
                assert stop.wait(4)
                on_delta("Поздняя часть")
                return "Ответ после отмены"
            if self.calls == 2:
                raise ChatError("Модель пропала")
            if self.calls == 3:
                assert history == []  # Only completed turns are sent as context.
                return "Новый ответ"
            assert history[-1] == {"role": "assistant", "content": "Новый ответ"}
            return "Продолжение"

    chat = ChatController(ScriptedCore())
    engine = create_engine(chat)
    assert engine.rootObjects()
    window = engine.rootObjects()[0]
    composer = window.findChild(QQuickItem, "composer")
    send = window.findChild(QQuickItem, "sendButton")
    picker = window.findChild(QQuickItem, "modelPicker")
    app, test = qt

    def click_send():
        app.processEvents()
        point = send.mapToScene(send.boundingRect().center()).toPoint()
        test.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)

    def send_text(text):
        composer.setProperty("text", text)
        click_send()
        assert composer.property("text") == ""

    def last_reply():
        transcript = chat.transcript
        return transcript.data(transcript.index(transcript.rowCount() - 1), transcript.Body)

    try:
        chat.refreshModels()
        wait_for(qt, lambda: chat.canSend)
        assert picker.property("currentIndex") == 0
        picker.activated.emit(1)
        assert chat.selectedIndex == 1
        send_text("Первый вопрос")
        wait_for(qt, lambda: last_reply() == "Видимая часть")
        assert chat.busy
        window.resize(360, 480)
        click_send()
        wait_for(qt, lambda: not chat.busy)
        assert chat.status == "Генерация остановлена."
        assert last_reply() == "Видимая часть"

        send_text("Ошибка")
        wait_for(qt, lambda: not chat.busy)
        assert chat.error == "Модель пропала"
        send_text("Повторная отправка")
        wait_for(qt, lambda: not chat.busy)
        assert last_reply() == "Новый ответ" and not chat.error

        composer.setProperty("text", "Продолжим")
        composer.forceActiveFocus()
        test.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        wait_for(qt, lambda: last_reply() == "Продолжение")
    finally:
        window.close()
        chat.close()


def test_catalog_failure_and_refresh(qt):
    from localmind.native_preview.controller import ChatController

    class RecoveringCore:
        calls = 0

        def models(self):
            self.calls += 1
            if self.calls == 1:
                raise httpx.ConnectError("unavailable")
            if self.calls == 2:
                return [], ""
            return ["recovered:local"], ""

    chat = ChatController(RecoveringCore())
    try:
        chat.refreshModels()
        wait_for(qt, lambda: not chat.loading)
        assert not chat.canSend and "недоступен" in chat.error

        chat.refreshModels()
        wait_for(qt, lambda: not chat.loading)
        assert not chat.canSend and "нет установленных моделей" in chat.error

        chat.refreshModels()
        wait_for(qt, lambda: chat.canSend)
        assert chat.models == ["recovered:local"] and not chat.error
    finally:
        chat.close()
