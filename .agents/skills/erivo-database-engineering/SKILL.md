---
name: erivo-database-engineering
description: Изменения схемы, SQL, партиций и retention Erivo. Используй для Alembic, конкурентных записей PostgreSQL и проверки поведения Lite на SQLite.
---

# Схема и данные

Сопоставь модель, запрос репозитория и `migrations/versions`. Проверь `erivo/runners/migrate.py`. Pro выполняет Alembic и подготовку очереди Procrastinate, Lite вызывает create_schema. Успех на пустой SQLite не доказывает обновление существующего файла.

- Миграция. Сверь `uv run --locked alembic heads` и цепочку down_revision. На одноразовой БД нужного профиля проверь `make migrate` с нуля, с предыдущей поддерживаемой схемы с данными и повторно. Явно задай тестовые DATABASE_URL и VALKEY_URL до запуска. Сравни строки, ключи, значения по умолчанию и чтение старых записей. Укажи длительность блокировок и путь возврата. Для необратимого DDL проверь восстановление копии.
- Конкуренция. Для двух транзакций с одним ключом проверь уникальность и счётчики при commit и rollback первой. Для индекса сравни планы и число прочитанных строк на одинаковом распределении проектов и дат. EXPLAIN ANALYZE исполняет запрос, используй изолированную копию.
- История. В `erivo/domains/events/partitions.py` сверь UTC-границу суток, advisory lock и самый длинный retention до удаления целой партиции. Проверь два проекта с разными сроками, повтор очистки, ссылки на файлы, receipts и occurrences. Для Lite проверь построчную очистку отдельно.

```bash
uv run --locked python -m pytest -q tests/test_sampling_partitions.py tests/test_reliability.py tests/test_lite_bootstrap.py tests/test_discover.py
make integration
```

Integration требует Docker. Отдельно укажи, какие переходы версий реально проверены. Устраняй расхождение в ограничении БД, запросе или миграции по месту его возникновения. Повтори проверку с теми же данными.
