"""Storage operations run on the native chat worker."""

import json
from dataclasses import dataclass

from localmind.conversations import ConversationStore, conversations
from localmind.paths import PRIVATE, atomic_json, ordinary_tree


@dataclass
class Session:
    chats: list[dict]
    active: str
    messages: list[dict]


class History:
    def __init__(self, store: ConversationStore = conversations, preferences=PRIVATE / "native-preview.json"):
        self.store = store
        self.preferences = preferences

    def preferred_model(self):
        try:
            values = json.loads(ordinary_tree(self.preferences).read_text(encoding="utf-8"))
            if isinstance(values, dict) and isinstance(values.get("model"), str):
                return values["model"]
        except (ValueError, OSError):
            pass
        return ""

    def select_model(self, name):
        atomic_json(self.preferences, {"model": name})

    def open(self, key=""):
        chats = self.store.list()
        if not key and chats:
            key = chats[0]["conversation_id"]
        messages = self.store.read(key)["messages"] if key else []
        return Session(chats, key, messages)

    def create(self):
        return self.open(self.store.create())

    def delete(self, key):
        self.store.delete(key, confirmed=True)
        return self.open()

    def save(self, key, prompt, answer, model):
        key = key or self.store.create()
        conversation = self.store.acquire(key)
        try:
            conversation.remember(prompt, {"answer": answer, "actual_model": model, "engine": "ollama"})
        finally:
            self.store.release(conversation)
        return key, conversation.title
