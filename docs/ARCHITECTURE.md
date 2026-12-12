# Карта LocalMind

| Вход или область | Куда идти |
| --- | --- |
| Запуск | `start.py:main` поднимает Uvicorn на 127.0.0.1. `localmind/desktop.py:main` резервирует listener, запускает backend в потоке, создаёт `desktop_shell.py:DesktopWindow`. Windows `installer/LocalMind.cs` и Arch `installer/linux/localmind` вызывают desktop. |
| Интерфейс | `static/index.html`, `assets/app.js` — чат, NDJSON, черновики, запись. `interface.js` — навигация, фокус, настройки. `product.js` — домашний экран, голос, человекочитаемые состояния. `models.js`, `setup.js`, `downloads.js`, `access.js`, `storage.js` — свои диалоги. CSS в `app.css` и `desktop.css`. |
| Backend | `server.py:lifespan` владеет ресурсами приложения, HTTP middleware проверяет origin/host/loopback и ограничивает тела. `_entry`, `chat`, `chat_stream` используют `requests.py:RequestStore` для отмены, дедупликации и доставки результата. |
| Намерение и LLM | `orchestration.py`, `intents.py`, `agent.py:prepare_reply/complete_reply`, `llm_planner.py`. Ollama через `agent.py:ollama_chat` и `model_manager.py`. Локальный движок, хранилища и восстановление в `ollama_runtime.py`, `model_stores.py`, `model_routes.py`. |
| Голос | `voice.py` валидирует звук и выбирает профили. `asr_worker.py` → `stt_worker.py` → PyAV/Whisper. `speech_worker.py` → `tts_worker.py` → локальный голос. `voice_runtime.py` и `resource_setup.py` готовят зависимости по согласию. UI держит распознанный текст редактируемым перед отправкой. |
| ОС и дом | `apps.py`, `linux_apps.py` — проверяемый каталог Windows и Linux. `desktop_tools.py`, `window_tools.py`, `windows_state.py`, `hyprland_windows.py` — узкие OS-адаптеры. `devices.py`, `home_assistant.py`, `home_routes.py` — DEMO и разрешённые HA-сущности. |
| Разрешения | `personal_permissions.py`, `access_rules.py`, `file_access.py`, `file_mutations.py`. Повторная проверка действующей политики и цели перед адаптером. Операции записи требуют подтверждения. Журнал в `action_journal.py`. |
| Файлы и экран | `smart_search.py`, `file_requests.py`, `retrieval.py`, `workspaces.py` и `workspace_index.py`; вложения через `attachments.py` и `document_worker.py`; захват экрана через `vision.py`, `vision_portal.py`. |
| Хранение | `paths.py` — каталог профиля, перенос и атомарные записи. `settings.py` — окружение и дефолты. `product_state.py`, `setup_routes.py` — onboarding и предпочтения. `conversation_db.py` + `conversations.py` — SQLite, контекст, черновики и история между запусками; выгрузка в `conversation_export.py`. |
| Проверка и релиз | `tests/test_*.py` — pytest, `tests/*.test.cjs` — DOM, `tests/browser/` — Chromium. `scripts/quality-gate.sh`, `PKGBUILD`, `scripts/build_windows.py`, `installer/LocalMind.iss`, `.github/workflows/`. |

Решение о действии принимает backend. Ответ модели проходит проверку аргументов
и разрешений. NDJSON доставляет статус исполнения независимо от текста модели.
Повтор запроса привязан к ID, payload и экземпляру backend. После рестарта
восстанавливается история, а одноразовые разрешения и retry-контекст пересоздаются.

Точки риска при зависании: `desktop._stop_backend` ждёт Uvicorn; `server.lifespan`
останавливает активные запросы и workers; Ollama и ASR/TTS могут долго запускаться
нативно; загрузки и индексирование делят I/O с пользовательскими операциями. При
диагностике сверяй backend, process shutdown и отзывчивость интерфейса отдельно.
Тесты и оборудование перечислены в [TESTING.md](TESTING.md).

Долг: `server.py` и `app.js` совмещают несколько областей ответственности, а старые
скрипты smoke частично пересекаются. Декоративная сцена живёт в отдельно запускаемом
наборе Playwright. Покрытие различий Windows, Wayland/X11 и голосовых устройств
зависит от доступных машин.
