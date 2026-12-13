"""Qt models and queued results for the native chat window."""

from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Property, Qt, Signal, Slot

from localmind.generation import cancellation

from .chat import ChatError, CoreChat, RequestStop
from .history import History


class Transcript(QAbstractListModel):
    Speaker = Qt.ItemDataRole.UserRole + 1
    Body = Speaker + 1

    def __init__(self, parent):
        super().__init__(parent)
        self._rows = []

    def roleNames(self):
        return {self.Speaker: b"speaker", self.Body: b"body"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role):
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        return row.get(role)

    def replace(self, messages):
        self.beginResetModel()
        self._rows = [{self.Speaker: m["role"], self.Body: m["content"]} for m in messages]
        self.endResetModel()

    def append(self, speaker, body):
        row = len(self._rows)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rows.append({self.Speaker: speaker, self.Body: body})
        self.endInsertRows()

    def update_reply(self, body):
        self._rows[-1][self.Body] = body
        index = self.index(len(self._rows) - 1)
        self.dataChanged.emit(index, index, [self.Body])


class ChatController(QObject):
    changed = Signal()
    messageSent = Signal()
    _catalog_ready = Signal(list, str, str)
    _delta = Signal(str)
    _completed = Signal(str, str)
    _opened = Signal(object)
    _saved = Signal(str, str)
    _storage_error = Signal(str)
    _preference_error = Signal()
    restorePrompt = Signal(str)
    conversationChanged = Signal()
    sessionOpened = Signal()

    def __init__(self, core=None, history=None):
        super().__init__()
        self._core = core if core is not None else CoreChat()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="native-chat")
        self._transcript = Transcript(self)
        self._storage = history or History()
        self._chats = []
        self._active = ""
        self._messages = []
        self._initialized = False
        self._storing = False
        self._catalog_stop = RequestStop()
        self._catalog_error = ""
        self._models = []
        self._selected = ""
        self._loading = False
        self._stop = None
        self._prompt = ""
        self._partial = ""
        self._error = ""
        self._notice = ""
        self._closed = False
        queued = Qt.ConnectionType.QueuedConnection
        self._catalog_ready.connect(self._receive_models, queued)
        self._delta.connect(self._receive_delta, queued)
        self._completed.connect(self._receive_answer, queued)
        self._opened.connect(self._receive_session, queued)
        self._saved.connect(self._receive_saved, queued)
        self._storage_error.connect(self._receive_storage_error, queued)
        self._preference_error.connect(self._receive_preference_error, queued)

    @Property(QObject, constant=True)
    def transcript(self):
        return self._transcript

    @Property("QStringList", notify=conversationChanged)
    def titles(self):
        return [row["title"] for row in self._chats]

    @Property(int, notify=conversationChanged)
    def currentChat(self):
        return next((i for i, row in enumerate(self._chats)
                     if row["conversation_id"] == self._active), -1)

    @Property(bool, notify=changed)
    def storing(self):
        return self._storing

    @Property("QStringList", notify=changed)
    def models(self):
        return self._models

    @Property(int, notify=changed)
    def selectedIndex(self):
        return self._models.index(self._selected) if self._selected else -1

    @Property(bool, notify=changed)
    def loading(self):
        return self._loading

    @Property(bool, notify=changed)
    def busy(self):
        return self._stop is not None

    @Property(bool, notify=changed)
    def stopping(self):
        return self._stop is not None and self._stop.is_set()

    @Property(str, notify=changed)
    def error(self):
        return self._error or self._catalog_error

    @Property(str, notify=changed)
    def status(self):
        if self._storing:
            return "Обновляем историю…"
        if self._loading:
            return "Проверяем Ollama…"
        if self.stopping:
            return "Останавливаем генерацию…"
        if self.busy:
            return "Модель отвечает…" if self._partial else "Готовим ответ…"
        return self._notice

    @Property(bool, notify=changed)
    def canSend(self):
        return bool(self._initialized and self._selected and not self._loading and
                    not self.busy and not self._storing and not self._closed)

    def _open(self, operation, *args):
        if self._closed or self.busy or self._storing or self._loading:
            return
        self._storing = True
        self._error = self._notice = ""
        self.changed.emit()
        self._executor.submit(self._load_session, operation, args)

    def _load_session(self, operation, args):
        try:
            session = operation(*args)
        except Exception:
            self._storage_error.emit("Не удалось открыть историю. Проверьте доступ к данным и обновите список.")
        else:
            self._opened.emit(session)

    @Slot(object)
    def _receive_session(self, session):
        self._storing = False
        self._initialized = True
        self._active = session.active
        self._chats = session.chats
        self._messages = [{"role": m["role"], "content": m["content"]} for m in session.messages]
        self._transcript.replace(self._messages)
        self.sessionOpened.emit()
        self.conversationChanged.emit()
        self.changed.emit()

    @Slot()
    def createChat(self):
        self._open(self._storage.create)

    @Slot(int)
    def switchChat(self, index):
        if 0 <= index < len(self._chats) and index != self.currentChat:
            self._open(self._storage.open, self._chats[index]["conversation_id"])

    @Slot(bool)
    def deleteChat(self, confirmed):
        if confirmed and self._active:
            self._open(self._storage.delete, self._active)

    @Slot(str)
    def _receive_storage_error(self, message):
        self._storing = False
        self._initialized = False
        self._error = message
        self.changed.emit()

    @Slot()
    def refreshModels(self):
        if self._closed or self.busy or self._loading or self._storing:
            return
        if not self._initialized:
            self._open(self._storage.open)
        self._loading = True
        self._catalog_error = ""
        self._error = self._notice = ""
        self.changed.emit()
        self._executor.submit(self._load_catalog)

    def _load_catalog(self):
        token = cancellation.set(self._catalog_stop)
        try:
            names, default = self._core.models()
            preferred = self._storage.preferred_model()
            if preferred in names:
                default = preferred
        except Exception:
            self._catalog_ready.emit([], "", "Ollama недоступен. Проверьте его запуск и обновите список.")
        else:
            self._catalog_ready.emit(names, default, "")
        finally:
            cancellation.reset(token)

    @Slot(list, str, str)
    def _receive_models(self, names, default, error):
        self._loading = False
        self._models = names
        if self._selected not in names:
            self._selected = default if default in names else next(iter(names), "")
        self._catalog_error = error or ("В Ollama нет установленных моделей для чата." if not names else "")
        self.changed.emit()

    @Slot(int)
    def selectModel(self, index):
        if self.canSend and 0 <= index < len(self._models):
            self._selected = self._models[index]
            self._executor.submit(self._save_preference, self._selected)
            self._error = self._notice = ""
            self.changed.emit()

    def _save_preference(self, model):
        try:
            self._storage.select_model(model)
        except (OSError, ValueError):
            self._preference_error.emit()

    @Slot()
    def _receive_preference_error(self):
        self._error = "Модель выбрана только на этот сеанс. Проверьте доступ к каталогу данных."
        self.changed.emit()

    @Slot(str)
    def send(self, text):
        text = text.strip()
        if self._closed or not self.canSend or not text:
            return
        self._stop = RequestStop()
        self._prompt = text
        self._partial = self._error = self._notice = ""
        self._transcript.append("user", text)
        self._transcript.append("assistant", "")
        self.messageSent.emit()
        self.changed.emit()
        self._executor.submit(self._generate, text, self._messages, self._selected, self._stop)

    def _generate(self, text, history, model, stop):
        try:
            answer = self._core.stream(text, history, model, stop, self._delta.emit)
        except ChatError as exc:
            self._completed.emit("", str(exc))
        except Exception:
            self._completed.emit("", "Не удалось получить ответ. Проверьте Ollama и повторите запрос.")
        else:
            self._completed.emit(answer, "")

    @Slot(str)
    def _receive_delta(self, delta):
        if not self.busy or self.stopping:
            return
        first = not self._partial
        self._partial += delta
        self._transcript.update_reply(self._partial)
        if first:
            self.changed.emit()

    @Slot(str, str)
    def _receive_answer(self, answer, error):
        if self._closed:
            return
        if self.stopping or error:
            if self.stopping:
                self._notice = "Генерация остановлена."
                self._transcript.update_reply(self._partial or "Ответ остановлен.")
            else:
                self._error = error
                self._transcript.update_reply(self._partial or "Ответ недоступен.")
            self.restorePrompt.emit(self._prompt)
        else:
            # Cancellation and the handoff to persistence are serialized by Qt.
            self._transcript.update_reply(answer)
            self._storing = True
            self._answer = answer
            self._executor.submit(self._save, self._active, self._prompt, answer, self._selected)
        self._stop = None
        self.changed.emit()

    def _save(self, key, prompt, answer, model):
        try:
            key, title = self._storage.save(key, prompt, answer, model)
        except Exception:
            self._storage_error.emit("Ответ не сохранён. Проверьте доступ к данным и нажмите «Обновить».")
        else:
            self._saved.emit(key, title)

    @Slot(str, str)
    def _receive_saved(self, key, title):
        self._active = key
        self._chats = [{"conversation_id": key, "title": title},
                       *(row for row in self._chats if row["conversation_id"] != key)]
        self._messages.extend([{"role": "user", "content": self._prompt},
                               {"role": "assistant", "content": self._answer}])
        self._storing = False
        self.conversationChanged.emit()
        self.changed.emit()

    @Slot()
    def cancel(self):
        if self.busy and not self.stopping:
            self._stop.set()
            self.changed.emit()

    @Slot()
    def close(self):
        if self._closed:
            return
        self._closed = True
        self._catalog_stop.set()
        self.cancel()
        # Flush already accepted SQLite/preference writes before Qt destroys signals.
        self._executor.shutdown(wait=True)
