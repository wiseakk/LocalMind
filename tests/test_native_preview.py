import json
from threading import Event
from time import monotonic, sleep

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
    app, _ = qt
    deadline = monotonic() + 4
    while not condition():
        assert monotonic() < deadline, "Qt did not receive the expected update"
        app.processEvents()
        sleep(0.002)


@pytest.fixture
def history(tmp_path):
    from localmind.conversations import ConversationStore
    from localmind.native_preview.history import History

    return History(ConversationStore(path=tmp_path / "chat.sqlite3"), tmp_path / "model.json")


def test_native_qml_sends_streams_cancels_and_recovers(qt, history):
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

    chat = ChatController(ScriptedCore(), history)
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
        wait_for(qt, lambda: chat.canSend)
        assert chat.status == "Генерация остановлена."
        assert last_reply() == "Видимая часть"

        send_text("Ошибка")
        wait_for(qt, lambda: chat.canSend)
        assert chat.error == "Модель пропала"
        send_text("Повторная отправка")
        wait_for(qt, lambda: chat.canSend)
        assert last_reply() == "Новый ответ" and not chat.error

        composer.setProperty("text", "Продолжим")
        composer.forceActiveFocus()
        test.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        wait_for(qt, lambda: chat.canSend and last_reply() == "Продолжение")
        window.resize(600, 780)
        window.findChild(QQuickItem, "newChat").click()
        wait_for(qt, lambda: chat.canSend and len(chat.titles) == 2)
        assert chat.transcript.rowCount() == 0
        window.findChild(QQuickItem, "deleteChat").click()
        app.processEvents()
        assert len(history.store.list()) == 2
        window.findChild(QQuickItem, "confirmButton").click()
        wait_for(qt, lambda: chat.canSend and len(chat.titles) == 1)
        assert chat.transcript.rowCount() == 4
    finally:
        window.close()
        chat.close()


def test_catalog_failure_and_refresh(qt, history):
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

    chat = ChatController(RecoveringCore(), history)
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


def test_native_context_uses_full_messages_and_core_budget(monkeypatch):
    from localmind import agent
    from localmind.native_preview.chat import ChatError

    sent = []

    def respond(messages, tools, **kwargs):
        sent.append(messages)
        return {"content": '{"answer":"Ответ"}'}

    monkeypatch.setattr(agent, "ollama_chat", respond)
    core = CoreChat()
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": str(i)}
               for i in range(12)]
    model = "preview:local"
    prompt = "a" * 2100
    core.stream(prompt, history, model, Event(), lambda _: None)
    assert sent[-1][1:-1] == history
    assert sent[-1][-1]["content"] == prompt

    history[0]["content"] = "я" * 20000
    history[-2]["content"] = prompt
    core.stream("Продолжи", history, model, Event(), lambda _: None)
    assert sent[-1][-3]["content"] == prompt
    assert history[0] not in sent[-1]

    with pytest.raises(ChatError, match="контекст"):
        core.stream("я" * 20000, [], model, Event(), lambda _: None)
    assert len(sent) == 2


class EchoCore:
    def models(self):
        return ["one:local", "two:local"], "one:local"

    def stream(self, text, history, model, stop, on_delta):
        return f"{model} / {len(history)}"


def test_sqlite_switch_delete_and_restart(qt, history):
    from localmind.conversations import ConversationStore
    from localmind.native_preview.controller import ChatController
    from localmind.native_preview.history import History

    chat = ChatController(EchoCore(), history)
    prompt = "Пример " * 400
    try:
        chat.refreshModels()
        wait_for(qt, lambda: chat.canSend)
        chat.selectModel(1)
        chat.send(prompt)
        wait_for(qt, lambda: chat.canSend)
        first = history.store.list()[0]["conversation_id"]
        assert history.store.read(first)["messages"][0]["content"] == prompt.strip()
        chat.createChat()
        wait_for(qt, lambda: chat.canSend)
        assert chat.transcript.rowCount() == 0
        chat.send("Другая тема")
        wait_for(qt, lambda: chat.canSend)
        chat.switchChat(1)
        wait_for(qt, lambda: chat.canSend)
        assert chat.transcript.data(chat.transcript.index(0), chat.transcript.Body) == prompt.strip()
        chat.deleteChat(False)
        assert len(history.store.list()) == 2
        chat.send("Продолжи")
        wait_for(qt, lambda: chat.canSend)
        assert history.store.read(first)["messages"][-1]["content"] == "two:local / 2"
    finally:
        chat.close()

    restarted = History(ConversationStore(path=history.preferences.parent / "chat.sqlite3"),
                        history.preferences)
    chat = ChatController(EchoCore(), restarted)
    try:
        chat.refreshModels()
        wait_for(qt, lambda: chat.canSend)
        assert chat.selectedIndex == 1
        assert len(chat.titles) == 2
        chat.switchChat(chat.titles.index(prompt.strip()[:80]))
        wait_for(qt, lambda: chat.canSend)
        assert chat.transcript.rowCount() == 4
        chat.deleteChat(True)
        wait_for(qt, lambda: chat.canSend)
        assert chat.titles == ["Другая тема"]
        assert len(restarted.store.list()) == 1
        chat.deleteChat(True)
        wait_for(qt, lambda: chat.canSend)
        assert chat.titles == [] and chat.transcript.rowCount() == 0
    finally:
        chat.close()


@pytest.mark.parametrize("phase", ["catalog", "cold", "stream"])
def test_interrupt_blocked_ollama_connection(qt, history, monkeypatch, phase):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from types import SimpleNamespace

    from PySide6.QtCore import QTimer

    from localmind import agent
    from localmind.native_preview.controller import ChatController

    waiting = Event()
    disconnected = Event()

    class Ollama(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if phase == "catalog" or self.path == "/api/chat":
                if phase == "stream":
                    self.send_response(200)
                    self.end_headers()
                    chunk = {"message": {"content": '{"answer":"' + "x" * 60}}
                    self.wfile.write(json.dumps(chunk).encode() + b"\n")
                waiting.set()
                self.connection.settimeout(5)
                try:
                    if not self.connection.recv(1):
                        disconnected.set()
                except ConnectionResetError:
                    disconnected.set()
                return
            data = {"models": [{"name": "preview:local", "size": 20}]}
            if self.path == "/api/show":
                data = {"capabilities": ["completion"]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.do_GET()

    with ThreadingHTTPServer(("127.0.0.1", 0), Ollama) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(agent, "settings", SimpleNamespace(ollama_url=url))
        chat = ChatController(history=history)
        try:
            chat.refreshModels()
            if phase != "catalog":
                wait_for(qt, lambda: chat.canSend)
                chat.send("Пример")
            wait_for(qt, waiting.is_set)
            if phase == "stream":
                wait_for(qt, lambda: chat.status == "Модель отвечает…")
            tick = Event()
            QTimer.singleShot(20, tick.set)
            wait_for(qt, tick.is_set)
            started = monotonic()
            if phase == "cold":
                chat.cancel()
                wait_for(qt, lambda: chat.canSend)
                assert chat.status == "Генерация остановлена."
            chat.close()
            assert disconnected.wait(1)
            assert monotonic() - started < 2
            assert not history.store.list()
        finally:
            chat.close()
            server.shutdown()
            worker.join()


def test_unavailable_ollama_allows_offline_history(qt, history, monkeypatch):
    import socket
    from types import SimpleNamespace

    from localmind import agent
    from localmind.native_preview.controller import ChatController

    history.save("", "Вопрос", "Ответ", "one:local")
    with socket.socket() as offline:
        # Keep the port reserved without listening so no live Ollama can answer.
        offline.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{offline.getsockname()[1]}"
        monkeypatch.setattr(agent, "settings", SimpleNamespace(ollama_url=url))
        chat = ChatController(history=history)
        try:
            chat.refreshModels()
            wait_for(qt, lambda: not chat.loading)
            assert "недоступен" in chat.error and not chat.canSend
            assert chat.transcript.rowCount() == 2
            chat.createChat()
            wait_for(qt, lambda: not chat.storing)
            assert len(chat.titles) == 2
            chat.switchChat(1)
            wait_for(qt, lambda: not chat.storing)
            assert chat.transcript.rowCount() == 2
        finally:
            chat.close()
