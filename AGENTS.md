# Erivo backend
Python 3.13 / uv / FastAPI / PostgreSQL / Valkey Streams. Backend only.

См. [стиль кода и проверки](CODE_STYLE.md).

- `make check`, `make test`, `make integration`, `make migrate`.
- Миграции создаются только автогенерацией Alembic через `make migration m="описание"`. Не пишите и не исправляйте операции миграций вручную. Если результат неверен, исправьте ORM-модели или настройки генерации и повторите генерацию.
- `erivo/core`: settings, pools, DI; `runners`: роли; `domains`: вертикальные модули; `tasks`: Procrastinate; `migrations`: схема.
- Ingest не импортирует SQL и не декодирует event JSON (кроме legacy event_id и явно включённых фильтров). Ключи через loader/cache. ACK только после commit, receipt защищает счётчики при sampling.
- Сервис владеет транзакцией; SQL в repository; I/O не блокирует loop. Не добавлять Kafka/Celery/ClickHouse/Elasticsearch. Не копировать код Sentry/Relay.
- Прежде чем добавлять функциональность, прочитайте [спецификацию](docs/specification.md) и [архитектуру](docs/architecture.md), включая ограничения и проверки. Не скрывайте отступления и непройденные проверки.
