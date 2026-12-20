---
name: erivo-sdk-compatibility
description: Проверка заявленной совместимости Erivo с SDK Sentry, wire-фикстурами, sentry-cli, source maps и нативными символами.
---

# Контракт SDK

Составь матрицу «SDK и версия / тип item / транспорт / наблюдение в API / источник доказательства». Разделяй реальный запуск, записанный envelope и синтетическую фикстуру. Привяжи ожидания к `examples/README.md` и `docs/specification.md`.

```bash
uv run --locked python -m pytest -q tests/test_sdk_matrix.py tests/test_sdk_batches.py tests/test_sdk_feedback.py tests/test_sdk_recordings.py tests/test_streamed_spans.py
uv run --locked python -m pytest -q tests/test_sourcemap.py tests/test_native.py
```

Для smoke используй окружение `.github/workflows/compatibility.yaml` с Node 24, зависимостями examples и Chromium. Для Go и Java отдельно проверь требования к toolchain и JAR в examples.

```bash
(cd examples && npm ci && npx playwright install chromium)
uv run --locked python scripts/sdk_check.py
uv run --locked python scripts/sdk_languages.py both
```

- Сверь DSN, framing, длину после распаковки, статусы и заголовки при ограничениях. При 200 дождись worker и сопоставь event_id, проект, связи span/log и повторную доставку через management API. Для feedback учитывай associated_event_id.
- Для ошибки React проверь загрузку артефактов через sentry-cli и восстановление исходной строки TSX в нужном релизе. Для native укажи фактический формат, debug ID и результат поиска кадра. Проверка ELF не покрывает PDB, PE или Breakpad.
- При расхождении сохрани обезличенную минимальную фикстуру, найди первый различающийся этап от envelope до DTO, исправь его и повтори исходный клиент. Отметь пропущенные форматы и версии.
