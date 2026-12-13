"""In-process text chat adapter to the existing LocalMind core."""

import socket
from threading import Event, Lock
from time import monotonic

from localmind.agent import PreparedReply, complete_reply
from localmind.generation import GenerationSettings, cancellation, turn_deadline
from localmind.model_manager import manager


class ChatError(Exception):
    """An error that can be shown to the user."""


class RequestStop(Event):
    """Interrupt the dedicated loopback connection even during a cold load."""

    def __init__(self):
        super().__init__()
        self._lock = Lock()
        self._socket = None

    def on_request(self, request):
        if self.is_set():
            raise InterruptedError("Cancelled")
        request.extensions["trace"] = self._trace

    def _trace(self, name, info):
        if name == "connection.connect_tcp.complete":
            with self._lock:
                self._socket = info["return_value"].get_extra_info("socket")
                if self.is_set():
                    self._interrupt()

    def _interrupt(self):
        if self._socket is not None:
            try:
                # The worker owns close(). shutdown wakes a thread blocked in recv().
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # The response may already have closed the socket.

    def set(self):
        with self._lock:
            super().set()
            self._interrupt()


class CoreChat:
    def models(self) -> tuple[list[str], str]:
        inventory = manager.inventory()
        return (
            list(dict.fromkeys(row["name"] for row in inventory["models"] if row["selectable"])),
            inventory["saved_model"],
        )

    def stream(self, text: str, history: list[dict], model: str, stop: Event, on_delta) -> str:
        # Enter the text-generation phase directly. The preview has no action dispatcher.
        prepared = PreparedReply(
            text=text,
            history=history,
            response_length="normal",
            compose_actions=False,
            started=monotonic(),
            initial={"action_results": []},
            dialogue=True,
            budget_full_history=True,
            generation=GenerationSettings(**(manager.generation(model) or {"model": model})),
            on_delta=on_delta,
        )
        cancel_token = cancellation.set(stop)
        deadline_token = turn_deadline.set(monotonic() + 90)
        try:
            result = complete_reply(prepared)
        finally:
            turn_deadline.reset(deadline_token)
            cancellation.reset(cancel_token)

        if result["engine"] != "ollama":
            message = {
                "generation_timeout": "Модель не ответила вовремя. Повторите запрос или выберите меньшую модель.",
                "insufficient_memory": "Не хватает памяти для запуска. Выберите меньшую модель.",
                "answer_incomplete": "Модель достигла лимита ответа. Попробуйте разбить вопрос на части.",
            }.get(result.get("generation_error"))
            if result["engine"] == "context-budget":
                message = result["answer"]
            raise ChatError(message or "Локальная модель не ответила. Проверьте Ollama и обновите список моделей.")
        return result["answer"]
