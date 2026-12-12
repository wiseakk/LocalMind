# Проверки LocalMind

Один раз подготовь окружение в venv и установи браузер. На Arch для релиза
потребуются `makepkg`, `bsdtar` и `desktop-file-validate`. Для GUI без X11/Wayland
установи Xvfb и xauth.

```bash
python -m pip install -r requirements-dev.txt -r requirements-quality.txt -r requirements-linux-desktop.txt
npm ci
npx --no-install playwright install chromium
./scripts/quality-gate.sh fast --base <base-SHA>
./scripts/quality-gate.sh full
./scripts/quality-gate.sh full --check
./scripts/quality-gate.sh release
```

`LOCALMIND_PYTHON` выбирает имеющийся интерпретатор. `fast` проверяет синтаксис
всегда, изменённые UI и Python-компоненты по diff. Изменения только в Python-тестах
запускают затронутые тесты. `full` запускает Ruff, весь pytest с JUnit и coverage,
проверки JS/ассетов/DOM, браузер и Qt. `release` требует одобренные визуальные
эталоны, чистый commit, две совпавшие Arch-сборки и smoke установленного payload.
На GitHub запускай **Source checks → Run workflow → candidate** на нужной ветке.
Linux и Windows пакеты зависят от проверок того же commit. Linux CI устанавливает
пакет через pacman, Windows CI использует установку и деинсталляцию Inno Setup.

В `.test-artifacts/wisea/<run>/` остаются `report.json`, логи, JUnit, coverage,
JSON Playwright, снимки, traces, измерения и данные о сборке. `last-<mode>.json`
указывает на последний законченный прогон режима. Отчёт проверяет SHA и хеш файлов,
включая незакоммиченные правки. `--pytest-timeout` настраивает верхнюю границу
ожидания. Для расследования читай лог с диска или запускай `rtk bypass <команда>`.
Версия Chromium закреплена через npm lockfile. CI кеширует pip/npm, локально
переиспользуются venv, npm и браузеры. Для legacy-сцены используй
`LOCALMIND_LEGACY_SCENE_TESTS=1 npm run test:ui` на тестовом сервере.

## Доказательства по сценариям

| Область | Автоматическая проверка |
| --- | --- |
| Запуск, закрытие, размер окна | `quality_smoke.py` проверяет фактическую загрузку Qt WebEngine, resize, снимок и освобождение listener. Playwright проверяет размеры и навигацию. |
| Настройки и колесо | `wisea-visual.spec.mjs` отправляет wheel, проверяет рост scrollTop, видимость нижней кнопки и её действие. Тема, настройки голоса/ответа и модель — `desktop`, `product`, `models` browser specs. |
| Чат, история, поток, отмена, повторы | `ui`, `product`, `blacksite` browser specs. API/SQLite: `test_history_*`, `test_persistent_conversations`, `test_ux3_recovery`, `test_worker_shutdown`. |
| Ollama недоступна и возвращается | Фикстуры `test_ollama_runtime`, `test_model_manager`, `test_ux3_recovery`; smoke запускается с заведомо отдельным локальным endpoint. |
| ASR, TTS, отсутствует микрофон | `test_asr_worker`, `test_speech_pipeline`, `test_voice`, `test_stt_hardening`, `test_worker_shutdown`; браузерные тесты с MediaDevices и WAV fixtures. |
| Запуск приложений, поиск, права, Home Assistant | `test_apps`, `test_linux_integration`, `test_file_access`, `test_smart_search`, `test_access_policy*`, `test_home_assistant`. Каталоги и устройства в моках, реальные файловые операции только с временными фикстурами. |
| Задержка и память | Двадцать запросов к настоящему loopback API, p95 и RSS процесса, ограниченные бюджеты. Для настоящего LLM/VRAM используй `scripts/eval_llm.py` на установленной модели, для голоса `scripts/benchmark_next.py` и `scripts/eval_stt.py` с разрешённым аудио. |

Микрофон, акустическое воспроизведение, WER на русских записях, VRAM при inference,
системные окна и HA-устройства требуют отдельного прогона на целевом оборудовании.
Используй действующую матрицу [QUALITY_GATES.md](QUALITY_GATES.md).

## Визуальный эталон

После просмотра стабильного SHA вручную скопируй 16 `wisea-*.png` со стандартного
Linux Chromium прогона из `screenshots/` в `tests/browser/visual-baseline/`. Добавь
`approved.json` с `source_sha` (полный SHA) и `renderer: linux-chromium-css`.
У обновления эталона отдельный коммит и просмотр разницы. Playwright запускается
с `--update-snapshots=none`. Qt снимок хранится отдельно, поскольку результат
зависит от Xvfb, Wayland/X11, DPI и шрифтов.

## Codex

Запусти новую локальную сессию Codex с `-C <путь к клону с веткой Wisea>`. Точный
путь для текущей установки указан в [HANDOFF.md](HANDOFF.md). Если Codex предлагает
проверить доверие к проекту, сначала проверь этот клон и подтверди его вручную.
Доверие родительскому репозиторию не распространяется на отдельный Git-клон.
В `/hooks` проверь и подтверди обе записи из `.codex/hooks.json`: `UserPromptSubmit`
включает контроль для `BUILD`, `Stop` читает результат и ограничивает продолжения.

`BUILD` включает `full`, `BUILD fast` — `fast`, `BUILD release` — `release`. Stop
даёт до трёх продолжений и сохраняет локальный статус. Для длинной задачи можно
задать `/goal` с SHA, режимом gate, критериями готовности и пределом повторов.
В обычных запросах тесты автоматически не запускаются.
[Hooks](https://learn.chatgpt.com/docs/hooks) · [Goals](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex)

## Снимок среды разработки 2026-12-13

- Codex CLI 0.177.3, Goals и hooks включены. Goals ответил о состоянии потока.
  Codex Doctor загрузил конфигурацию. Проверки HTTP/WebSocket ограничены сетью.
- Superpowers 7.1.0 доступен, прочитаны и использованы executing-plans и
  verification-before-completion. Context7 подтвердил доступ запросом актуальной
  справки Playwright. Context Mode отсутствует в обнаруженных skills, плагинах и MCP.
- RTK 0.49.0 выполнил команды, rewrite и bypass. `rtk verify` провёл 151
  проверку фильтров и отдельно сообщил, что его стандартный hook не установлен.
  В Codex есть включённая запись PreToolUse → `rtk hook codex`. Перехват именно
  этого канала инструментов и статистика экономии не подтверждены.
- В `codex mcp list` один включённый stdio-сервер Playwright. Ручной handshake
  и tools/list вернули 25 инструментов. Браузер сервиса ищет Chrome в
  `/opt/google/chrome/chrome`. Локальный Chromium проекта установлен, запуск
  ограничен политикой socket shutdown. Для CI используется Playwright из lockfile,
  поэтому глобальный MCP не нужен для gate.
- В кеше есть GitHub, Gmail, Calendar, Contacts, Drive, OpenAI Templates, Pages,
  Sites, Superpowers, Video, Visualize, Work Pets, Plugin Management и один пакет
  с ID приложения. Остальные плагины проверены по наличию, действия над внешними
  аккаунтами в этой задаче не выполнялись. Каталог CLI заблокирован сетью.
- CachyOS x86_64, Python 3.14.10, pytest 9.2.0, PySide6 6.12.0, PyAV 18.1.0,
  faster-whisper 1.2.1, CTranslate2 4.9.1, Ollama CLI 0.40.21. Ollama API и
  NVIDIA недоступны для прогона. Node 26.15.0, npm 12.2.3, Git 2.56.1,
  gh 2.107.0, makepkg 7.1.0, Xvfb и desktop-file-validate найдены. CLI gh
  не смог подтвердить авторизацию через запрещённый прокси.
- Ruff и pytest-cov входят в dev-зависимости gate. Их установка в этой сессии
  ограничена сетью. Существующий Qt smoke использует PySide6 напрямую, Jest,
  отдельный runner pytest-qt и дублирующий Playwright MCP для CI не нужны.
