"""In-process text chat adapter to the existing LocalMind core."""

from threading import Event
from time import monotonic

from localmind.agent import PreparedReply, complete_reply
from localmind.generation import GenerationSettings, cancellation, turn_deadline
from localmind.model_manager import manager


class ChatError(Exception):
    """An error that can be shown to the user."""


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
