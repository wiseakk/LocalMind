"""Qt models and queued results for the native chat window."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Property, Qt, Signal, Slot

from .chat import ChatError, CoreChat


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

    def __init__(self, core=None):
        super().__init__()
        self._core = core if core is not None else CoreChat()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="native-chat")
        self._transcript = Transcript(self)
        self._history = []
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

    @Property(QObject, constant=True)
    def transcript(self):
        return self._transcript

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
        return self._error

    @Property(str, notify=changed)
    def status(self):
        if self._loading:
            return "Проверяем Ollama…"
        if self.stopping:
            return "Останавливаем генерацию…"
        if self.busy:
            return "Модель отвечает…" if self._partial else "Готовим ответ…"
        return self._notice

    @Property(bool, notify=changed)
    def canSend(self):
        return bool(self._selected and not self._loading and not self.busy)

    @Slot()
    def refreshModels(self):
        if self._closed or self.busy or self._loading:
            return
        self._loading = True
        self._error = self._notice = ""
        self.changed.emit()
        self._executor.submit(self._load_catalog)

    def _load_catalog(self):
        try:
            names, default = self._core.models()
        except Exception:
            self._catalog_ready.emit([], "", "Ollama недоступен. Проверьте его запуск и обновите список.")
        else:
            self._catalog_ready.emit(names, default, "")

    @Slot(list, str, str)
    def _receive_models(self, names, default, error):
        self._loading = False
        self._models = names
        if self._selected not in names:
            self._selected = default if default in names else next(iter(names), "")
        self._error = error or ("В Ollama нет установленных моделей для чата." if not names else "")
        self.changed.emit()

    @Slot(int)
    def selectModel(self, index):
        if not self.busy and not self._loading and 0 <= index < len(self._models):
            self._selected = self._models[index]
            self._error = self._notice = ""
            self.changed.emit()

    @Slot(str)
    def send(self, text):
        text = text.strip()
        if self._closed or not self.canSend or not text:
            return
        if len(text) > 2000:
            self._error = "Сообщение должно содержать до 2000 символов."
            self.changed.emit()
            return

        self._stop = Event()
        self._prompt = text
        self._partial = self._error = self._notice = ""
        self._transcript.append("user", text)
        self._transcript.append("assistant", "")
        self.messageSent.emit()
        self.changed.emit()
        self._executor.submit(self._generate, text, self._history[:], self._selected, self._stop)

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
        if self.stopping:
            self._notice = "Генерация остановлена."
            self._transcript.update_reply(self._partial or "Ответ остановлен.")
        elif error:
            self._error = error
            self._transcript.update_reply(self._partial or "Ответ недоступен.")
        else:
            self._transcript.update_reply(answer)
            self._history = [*self._history[-6:], {"role": "user", "content": self._prompt},
                             {"role": "assistant", "content": answer}]
        self._stop = None
        self.changed.emit()

    @Slot()
    def cancel(self):
        if self.busy and not self.stopping:
            self._stop.set()
            self.changed.emit()

    @Slot()
    def close(self):
        self._closed = True
        self.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
