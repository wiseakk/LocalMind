# LocalMind contributor guidance

Read the [product requirements](docs/DEVCREW_MASTER_MISSION.md),
[quality gates](docs/QUALITY_GATES.md), [recorded user failures](docs/USER_FAILURES.md),
[Russian STT scenarios](docs/STT_TEST_SET.csv) and
[conference notes](docs/CONFERENCE_2026_NOTES.md) before changing behavior.

- Keep the application runnable. Use small isolated commits and check changes before merging.
- Preserve loopback-only defaults. Keep inference local by default and require explicit setup for downloads.
- Route operating-system actions through declared tools, checked targets and user authorization. Keep mutation confirmation and avoid force-closing apps.
- Run `python -m pytest -q`. Use fixtures for Ollama and Home Assistant in CI. Describe real microphone, GPU and platform checks separately.
- Preserve user profiles, files and models. Update [status](docs/STATUS.md) and [decisions](docs/DECISIONS.md) at each milestone.
- Keep the [offline demo](docs/QUICK_DEMO.md), [troubleshooting](docs/LINUX_INSTALL.md#диагностика) and [defense Q&A](docs/DEFENSE_QA.md) accurate.

## Проверки и передача задачи

- Используй `docs/ARCHITECTURE.md` для поиска входов и `docs/HANDOFF.md` для продолжения.
- Во время изменений запускай `./scripts/quality-gate.sh fast --base <base-SHA>`.
  Перед передачей запускай `full`, перед кандидатом `release` на Arch или Source checks
  с `candidate`. Сверяй актуальность отчёта через тот же режим с `--check`.
- Полные логи и артефакты лежат в `.test-artifacts/wisea/`. Прочитай нужный фрагмент.
  Для обзорных команд используй RTK. При необходимости полного вывода используй
  `rtk bypass <команда>` или исходный лог.
- После ручного подтверждения в Codex `BUILD`, `BUILD fast` и `BUILD release` включают
  контроль завершения задачи. Команды, покрытие и ограничения описаны в `docs/TESTING.md`.
