---
name: erivo-ingestion-reliability
description: Диагностика потерь, повторов и перегрузки Erivo от SDK envelope через Valkey Streams до commit, ACK, reclaim и dead-letter.
---

# Доставка и повторная обработка

Пройди `erivo/domains/ingest/buffer.py`, `erivo/domains/ingest/recovery.py` и `erivo/domains/pipeline/service.py`. Для одного проекта и event_id сверь HTTP, stream, pending, receipt, occurrence, payload и счётчики issue.

| Сценарий | Критерий |
| --- | --- |
| Перегрузка или отказ буфера | 503 с Retry-After, следующий допустимый запрос можно принять. Проверка длины, dedup и XADD атомарны. Квота даёт 429 |
| Остановка до commit | Откат без ACK, другой worker забирает pending через reclaim |
| Потеря ACK после commit | Повтор с receipt не меняет times_seen и buckets даже без сохранённого payload |
| Необрабатываемый item | Разделение batch сохраняет соседние записи. Окончательный ACK допустим после успешной записи в ingest:dead |
| Общий ID у разных сегментов | Разные replay-сегменты или обновления check-in не теряются при dedup |

```bash
uv run --locked python -m pytest -q tests/test_ingest.py tests/test_reliability.py tests/test_occurrence_replay.py tests/test_sampling_diversity.py tests/test_batch_limits.py
uv run --locked python -m pytest -q tests/test_integration.py::test_ingest_pipeline_and_repeat
```

Вторая команда требует Docker. Для реального reclaim по `docs/scale.md` используй `.venv/bin/python -u -m scripts.scale_check --events 256 --groups 64 --concurrency 16` с локальными образами. Дождись сверки ID, счётчиков и пустых очередей. Скрипт останавливает свой worker до commit и отдельно воспроизводит запись после commit.

Локализуй первое расхождение. Исправляй порядок операций или ключ дедупликации на этом этапе. Не скрывай потерю очисткой pending. Отдельно укажи best-effort эффекты после commit и потерю буфера Lite при рестарте.
