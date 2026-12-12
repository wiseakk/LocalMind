---
name: wisea-quality
description: Проверяй изменения LocalMind и готовь кандидаты через единый Wisea Quality Gate.
---

1. Определи затронутые входы по docs/ARCHITECTURE.md и сценарии по docs/TESTING.md.
2. Во время работы запускай `./scripts/quality-gate.sh fast --base <base-SHA>`.
3. Перед передачей изменений запусти `./scripts/quality-gate.sh full`. Проверяй отчёт
   текущего состояния через `./scripts/quality-gate.sh full --check`.
4. Для кандидата используй чистый коммит и `release` на Arch или workflow Source checks
   с опцией `candidate`. Запиши SHA, статус обоих пакетов и пути к артефактам.
5. Если проверка обязательна и заблокирована, обнови docs/HANDOFF.md и укажи BLOCKED.
   Полные отчёты и логи под .test-artifacts/wisea. В контекст бери нужный фрагмент.
