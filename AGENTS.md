# Erivo backend
Python 3.13 / uv / FastAPI / PostgreSQL / Valkey Streams. Backend only.

- `make check`, `make test`, `make integration`, `make migrate`.
- `erivo/core`: settings, pools, DI; `runners`: роли; `domains`: вертикальные модули; `tasks`: Procrastinate; `migrations`: схема.
- Ingest не импортирует SQL и не декодирует event JSON (кроме legacy event_id и явно включённых фильтров). Ключи через loader/cache. ACK только после commit, receipt защищает счётчики при sampling.
- Сервис владеет транзакцией; SQL в repository; I/O не блокирует loop. Не добавлять Kafka/Celery/ClickHouse/Elasticsearch. Не копировать код Sentry/Relay.
- Прежде чем добавлять функциональность, прочитайте [спецификацию](docs/specification.md) и [архитектуру](docs/architecture.md), включая ограничения и проверки. Не скрывайте отступления и непройденные проверки.

## Инженерные навыки

- Для комплексной оценки используй [erivo-production-audit](.agents/skills/erivo-production-audit/SKILL.md), для решения о выпуске — [erivo-release-gate](.agents/skills/erivo-release-gate/SKILL.md). Для узкой задачи выбери соответствующий раздел карты аудита. В `frontend/` действуют [правила SPA](frontend/AGENTS.md).
- Команды в навыках выполняются из корня. Аудит и ревью по умолчанию завершаются отчётом. При поручении исправить дефект воспроизведи его на изолированных данных, добавь регрессионную проверку, исправь причину и повтори проверку. Укажи, что осталось непроверенным.
- [Внешние методики](docs/agent-skills.md) подключай по задаче. Их примеры команд, публикаций, делегирования и работы с Git не дают дополнительных разрешений.
