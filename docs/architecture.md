# Архитектура Erivo

Документ описывает устройство текущей реализации, границы ответственности, эксплуатационные профили и известные ограничения. Требования к продукту собраны в [спецификации](specification.md). Код и миграции остаются источником точных контрактов.

## Контекст и процессы

```mermaid
flowchart LR
    SDK["Приложения с Sentry SDK"] -->|envelope / store| API["API · Granian / FastAPI"]
    Browser["Браузер · React"] -->|management API / SSE| API
    Agent["AI-клиент"] -->|MCP| MCP["Отдельный MCP-процесс"]
    MCP -->|HTTP + API-токен| API
    API -->|приём| Stream[("Valkey Streams")]
    API -->|чтение и управление| DB[("PostgreSQL")]
    Worker["Worker · pipeline"] -->|consumer group| Stream
    Worker -->|транзакции| DB
    Worker -->|вложения, символы| Files[("Local / S3")]
    Beat["Beat · Procrastinate"] -->|периодические задачи| DB
    Worker -->|алерты| External["SMTP / webhook / Slack / Telegram"]
    Beat -->|uptime HTTP| Targets["Проверяемые сервисы"]
```

Команда `python -m erivo run` выбирает роль по `SERVER_ROLE`. API запускает Granian с FastAPI, worker обрабатывает поток и очередь уведомлений, beat выполняет периодические задачи. `all` объединяет обязанности в одном процессе. Приложение использует asyncio, uvloop и общий HTTP-клиент. DI-контейнер Dishka создаёт зависимости уровня приложения и запроса, `TaskSupervisor` управляет фоновыми задачами и их остановкой.

## Карта репозитория и слои

| Путь | Ответственность |
| --- | --- |
| `erivo/runners/` | CLI, фабрика API, роли и миграции |
| `erivo/core/` | настройки, DI, подключение к БД и Valkey, шифрование, адаптеры SQL |
| `erivo/api/` | общие зависимости, ошибки, cursor pagination и Live SSE |
| `erivo/domains/ingest/` | приём протокола, ключи, лимиты, framing и поток |
| `erivo/domains/pipeline/` | нормализация, группировка, scrub, символикация и сохранение |
| `erivo/domains/{identity,organizations,projects}/` | пользователи, токены, организации, роли, проекты и ключи |
| `erivo/domains/{issues,events}/` | ошибки, события, поиск, комментарии, файлы и хранение |
| `erivo/domains/{telemetry,releases,dashboard,alerts,outcomes}/` | телеметрия, релизы, аналитика, уведомления и результаты приёма |
| `erivo/tasks/` | задачи Procrastinate |
| `erivo/mcp/` | MCP-сервер и клиент management API |
| `frontend/` | React SPA, типизированный API-клиент, локализация и компоненты |
| `migrations/`, `tests/`, `scripts/` | Alembic, проверки, seed и бенчмарки |

Контроллер проверяет и преобразует вход, сервис управляет сценарием и транзакцией, репозиторий выполняет SQL. `erivo/core/container.py` связывает зависимости. Ingest отделён от SQL import-linter контрактом, а загрузчик ключей работает за интерфейсом cache/loader.

```mermaid
flowchart TD
    HTTP["HTTP"] --> C["Controller / Pydantic DTO"]
    C --> S["Domain service"]
    S --> T["Database.transaction()"]
    T --> R["Repository · SQLAlchemy"]
    R --> D[("База данных")]
    S --> IO["Redis / storage / HTTP"]
    DI["Dishka · app и request scope"] -.-> C
    DI -.-> S
```

## Ingest и граница подтверждения

```mermaid
sequenceDiagram
    participant SDK
    participant API as Ingest controller
    participant Cache as Key cache / loader
    participant VK as Valkey Stream
    participant W as Pipeline worker
    participant DB as PostgreSQL / SQLite
    SDK->>API: Envelope / legacy store
    API->>API: Размер, декомпрессия, framing
    API->>Cache: Проверка DSN и настроек проекта
    Note over Cache,DB: При cache miss loader читает настройки из БД
    API->>API: Rate limit, квоты, фильтры
    API->>VK: Lua: dedup + проверка XLEN + XADD
    VK-->>API: Принято / дубликат / буфер заполнен
    API-->>SDK: 200 / 429 / 503
    W->>VK: XREADGROUP / reclaim pending
    W->>W: Нормализация, scrub, символикация
    W->>DB: Receipt, issue, агрегаты, payload и telemetry
    DB-->>W: Commit
    W->>VK: XACK + XDEL
```

`IngestController` читает ограниченное тело, разбирает заголовки envelope и проверяет публичный ключ. Пределы по умолчанию — 20 МиБ envelope, 1 МиБ event и 20 МиБ attachment. Декомпрессия поддерживает gzip, deflate, Brotli и zstd. Raw endpoint не импортирует SQL и не разбирает JSON события за исключениями из спецификации.

После распаковки envelope ingest проверяет длину payload каждого `span` item (до 6 МиБ) и каждого `log`, `session` или `sessions` item (до 1 МиБ) без разбора JSON. Превышение отклоняет весь envelope с HTTP 413 до записи в буфер. Worker после декодирования JSON, но до scrub считает все элементы массива пакетного `log`, `span` или `sessions`, включая невалидные. Заголовок `item_count` не используется. При превышении 1000 записей отклоняется весь item, без обрезки.

`EventBuffer` использует поток `ingest:events`, группу `pipeline` и `ingest:dead`. Lua-операция объединяет dedup, проверку длины и XADD, ключ дедупликации живёт 600 секунд. Hard limit защищает буфер. События не обрезаются аварийным MAXLEN. Worker периодически забирает pending через reclaim. После двух ошибок batch делится пополам, одиночный неуспешный элемент попадает в dead-letter. Значение `PIPELINE_MAX_DELIVERIES` ограничивает повторные доставки при reclaim.

HTTP 200 подтверждает постановку в буфер. Redis/Valkey и его конфигурация определяют долговечность уже принятого пакета. В Pro Compose включает AOF с `appendfsync everysec`. При переносе в dead-letter запись исходного потока подтверждается после сохранения в dead-letter, без commit события в БД. Дополнительные сбои и недоставленные post-commit эффекты перечислены ниже.

## Pipeline и состояние данных

```mermaid
flowchart TD
    E["Batch из Stream"] --> P["Настройки проектов и Scrubber"]
    P --> A["Attachment → Local / S3"]
    P --> N["Event → символикация → normalize → fingerprint"]
    P --> T["Telemetry → модели"]
    N --> TX
    A --> TX
    T --> TX
    subgraph TX["Транзакция БД"]
        Lock["Блокировка проектов"] --> Receipt["event_receipts · дедупликация"]
        Receipt --> Group["Issues, ownership, регрессии"]
        Group --> Agg["Счётчики, теги, buckets, outbox"]
        Agg --> Store["Sampling и сохранение payload"]
        Store --> Rows["Releases, attachments, telemetry"]
    end
    TX -->|commit| Side["HLL, частоты и Live Pub/Sub"]
    Side --> Ack["ACK + удаление из Stream"]
```

Подготовка выполняется до транзакции. Вложения записываются под ключом с SHA-256, для ошибок выполняются символикация и нормализация. Ресурсоёмкая обработка и файловый I/O выносятся из event loop. В транзакции проекты блокируются в согласованном порядке. Receipt резервирует event до изменения агрегатов, fingerprint связывает событие с issue, затем обновляются счётчики, hourly buckets, теги, релизы и alert outbox. Полные payload отбираются по лимиту `STORE_PER_ISSUE_HOURLY` (или `store_per_issue_hourly` проекта) для каждой issue и часа приёма; уже сохранённые payload не вытесняются. Если все кандидаты помещаются, отбор не нужен; если осталось одно место, сохраняется первый кандидат в порядке батча. При нехватке нескольких мест отбор сначала берёт первый и последний примеры в порядке батча, затем ещё не представленные в отборе пары `release/environment`, а оставшиеся места заполняет примерами, закрывающими наибольшие пробелы по времени. Sampling не меняет счётчики, receipts или обработку вложений.

Группировка берёт последнее исключение в цепочке и выбирает in-app кадры, если они присутствуют. Имя модуля и функции нормализуется, включая удаление хэша сборки. Исключения без стека и текстовые сообщения группируются по нормализованному тексту. Пользовательский fingerprint может включать `{{ default }}`.

PostgreSQL использует временную таблицу и COPY для событий. В SQLite используется bulk insert с `ON CONFLICT DO NOTHING`. После commit обновляются HyperLogLog пользователей, частотные ключи и Pub/Sub, а затем поток подтверждается. Эти эффекты best effort: исключение логируется, но не откатывает уже завершённую транзакцию. Файлы могут остаться без ссылки при последующем сбое транзакции.

```mermaid
erDiagram
    ORGANIZATION ||--o{ PROJECT : contains
    ORGANIZATION ||--o{ MEMBERSHIP : has
    USER ||--o{ MEMBERSHIP : joins
    PROJECT ||--o{ PROJECT_KEY : receives
    PROJECT ||--o{ ISSUE : groups
    ISSUE ||--o{ EVENT : stores
    ISSUE ||--o{ ISSUE_OCCURRENCE : indexes
    ISSUE ||--o{ ISSUE_STAT_BUCKET : counts
    ISSUE ||--o{ ISSUE_TAG_VALUE : indexes
    ISSUE ||--o{ COMMENT : discusses
    PROJECT ||--o{ TRANSACTION : records
    PROJECT ||--o{ LOG_RECORD : records
    PROJECT ||--o{ METRIC_POINT : records
    PROJECT ||--o{ REPLAY_SEGMENT : records
    PROJECT ||--o{ PROFILE_RECORD : records
    PROJECT ||--o{ ALERT_RULE : defines
    ALERT_RULE ||--o{ ALERT_DELIVERY : schedules
    ORGANIZATION ||--o{ DASHBOARD : owns
```

Схематичные связи отражают основные области данных, полный состав полей и ограничений задан ORM-моделями и миграциями. `trace_id` связывает транзакции и логи, `span_id` хранится как 16-символьная hex-строка. Payload событий сжимается zstd. PostgreSQL разбивает таблицу событий на дневные партиции, SQLite хранит обычную таблицу.

### Occurrences и история

`issue_occurrences` хранит одну строку на новую уникальную ошибку после receipt, в той же транзакции и независимо от sampling: ID проекта, issue и события, время события и приёма, `level`, `platform`, `release`, `environment` и scrubbed-теги. Это дополнительная запись в БД на каждую ошибку, а не на каждый сохранённый payload: место и стоимость записи растут со всем потоком ошибок за срок хранения, включая JSON/JSONB и три индекса (первичный ключ, issue/время события и проект/время приёма). Полного payload и универсального индекса по значениям тегов здесь нет. Retention удаляет occurrences по времени приёма с учётом срока проекта или глобального значения; удаление issue или проекта каскадное. При смене `settings.scrub` факты остаются: их теги очищаются, `release` и `environment` обнуляются. Накопленные счётчики и receipts сохраняются, а проекции тегов `IssueTagValue` удаляются для issues этого проекта. Старые payload не переписываются.

Бэкфилла нет. При включённых дополнительных правилах scrub (`deny_keys`, `ip` или `email`) поиск не использует запасные данные из старых `Event` и агрегированных тегов. Иначе для старых событий фильтры без тегов опираются на сохранённые payload-строки. Для issue без occurrences допустим запасной поиск по агрегированным тегам только по одному положительному теговому условию без других фильтров события, окружения или периода. По агрегатам нельзя доказать сочетание тегов на одном событии или их отсутствие. Без фильтров события период по-прежнему проверяется по `last_seen`. Исторические ошибки без payload не становятся доступны для точного поиска.

### Спаны и логи SDK

Worker собирает `span` items по проекту и trace ID, дедуплицирует спаны по span ID и хранит сегменты в существующей таблице транзакций. Поздний корень может объединить ранее записанные дочерние спаны; при наличии корня длительность берётся с него, а не суммируется по детям. Если классическая `transaction` и streamed-сегмент совпадают по проекту, trace ID и корневому span ID, worker сохраняет одну транзакцию с ID и исходными полями классического события. Дочерние спаны объединяются по span ID, при совпадении приоритет у классической версии. Пакеты логов разбираются по записям; одиночные логи сохраняют поддержку. Check-in может заменить `in_progress` на `ok` или `error` только для совпадающих ID, проекта и monitor slug.

### Сессии SDK

Индивидуальные `session` обновляются по `(project_id, sid)`, с проверкой `seq` или времени SDK и без возврата завершённой сессии в активную. Запоздалое обновление может восполнить недостающие метаданные и корректное время начала, не меняя итоговый статус, `seq`, число ошибок и длительность. Пакеты `sessions` содержат отдельные счётчики по release/environment и минуте начала UTC. Они не создают синтетических индивидуальных сессий; из них нельзя восстановить пользователей или число отдельных ошибок. Счётчики относятся к принятым пакетам: повторная обработка той же доставки защищена receipt, независимые отправки не сверяются по пользователям или session ID. Старые агрегаты не восстанавливаются.

## Символикация и релизы

Для JavaScript загружаются release files и artifact bundles с source maps. Pipeline использует debug ID или release/dist и кэш разобранных карт. Нативные debug files обрабатываются библиотекой Symbolic, SymCache размещается в FileStorage. В API доступны загрузка и список debug files. Ошибка символикации логируется и учитывается метрикой, исходное событие продолжает обработку.

Chunk upload проверяет SHA-1 частей, сборка bundle синхронная. Indexed source maps, сжатые multipart chunks и полная state machine assemble не реализованы. Реальная совместимость отдельных версий sentry-cli требует end-to-end проверки.

## Алерты и фоновые задачи

```mermaid
flowchart LR
    Event["Создание / регрессия issue"] --> Outbox[("Alert outbox")]
    Periodic["Beat / Lite maintenance"] --> Frequency["Проверка частоты и метрик"]
    Frequency --> Outbox
    Outbox --> Dispatch["Dispatcher"]
    Dispatch --> Delivery[("AlertDelivery")]
    Delivery --> Queue["Procrastinate / Lite drain"]
    Queue --> Channel["SMTP / webhook / Slack / Telegram"]
    Channel --> History["Статус, попытки, ошибка"]
```

New issue и regression используют scrubbed-снимок полей события, изменившего статус, в `notification_triggers`. Снимки удаляются после обработки outbox, при смене `settings.scrub` и по сроку хранения проекта. Строки outbox без снимка подходят только правилам без фильтров события. Частота считается за окно по времени приёма из occurrences; при отсутствии дополнительных правил scrub учитываются и сохранённые события без соответствующей occurrence, с тегами из их payload. Несохранённая история не восстанавливается. Для метрик окружение фильтруется до агрегации. Pro использует очереди Procrastinate с PostgreSQL connector. В Lite maintenance периодически выполняет drain outcomes и outbox, проверку частоты, метрик и uptime, пересчёт пользователей и retention. Uptime checker выбирает due-мониторы, проверяет URL и записывает check-in. Переход в ошибку (`down`) и возвращение из ошибки в `ok` (`recovered`) создают доставки активным uptime-правилам проекта в одной транзакции с сохранением результата проверки. Повтор того же состояния не создаёт уведомления; частотный порог и cooldown не управляют этими переходами.

Доставка внешнему сервису at-least-once. Cooldown в Valkey и запись в SQL не составляют общей транзакции. URL webhook и uptime проходят сетевую проверку, в Lite demo `ALLOW_PRIVATE_WEBHOOKS=true` позволяет локальные адреса.

## Профили развёртывания

| | Lite | Pro | Pro с аналитикой |
| --- | --- | --- | --- |
| Процессы | Один `all` | `api`, `worker`, `beat`, либо `all` | Те же роли |
| Хранение | SQLite и файловый каталог | PostgreSQL, локальное или S3 | PostgreSQL с pg_duckdb |
| Буфер | In-process fakeredis | Valkey Streams | Valkey Streams |
| Схема | `create_all` | Alembic и Procrastinate | Alembic, расширение pg_duckdb |
| Сборка | `compose.lite.yaml` | `compose.yaml` | `compose.analytics.yaml` |

Lite предназначен для локального или небольшого развёртывания. In-process fakeredis не сохраняет поток при перезапуске процесса. SQLite использует WAL, foreign keys и busy timeout, без партиций, COPY, SKIP LOCKED и Procrastinate. Lite запускается с одним worker-процессом.

В Pro миграции применяются отдельным сервисом до запуска ролей. В цепочке поставки `22af7cc1f231` создаёт `issue_occurrences`, `3f1e77d23e99` — `notification_triggers`, `1af4c7c34824` — `session_aggregates`. Это добавление таблиц без бэкфилла. В Lite они создаются через `create_all`. Downgrade соответствующих ревизий удаляет таблицы и накопленные в них данные. В режиме `ANALYTICS_ENGINE=duckdb` аналитические сессии используют расширение внутри PostgreSQL. Для JSONB-запросов сохраняется обычная PostgreSQL-сессия. DuckDB не поддерживается с SQLite.

Основные параметры собраны в `erivo/core/settings.py` и `.env.example`.

| Группа | Настройки |
| --- | --- |
| Процессы и доступ | `SERVER_ROLE`, `SERVER_WORKERS`, `SECRET_KEY`, `PUBLIC_URL`, `FRONTEND_ORIGINS`, `ENABLE_USER_REGISTRATION` |
| Инфраструктура | `DATABASE_URL`, `DB_POOL_SIZE`, `VALKEY_URL`, `ANALYTICS_ENGINE` |
| Файлы и уведомления | `FILE_STORAGE`, `FILE_STORAGE_PATH`, `S3_*`, `EMAIL_URL`, `ALLOW_PRIVATE_WEBHOOKS` |
| Приём | `INGEST_MAX_*`, `INGEST_BUFFER_HIGH_WATERMARK`, `INGEST_BUFFER_HARD_MAXLEN` |
| Обработка | `PIPELINE_BATCH_SIZE`, `PIPELINE_BATCH_MAX_WAIT_MS`, `PIPELINE_MAX_DELIVERIES`, `FINGERPRINT_CACHE_SIZE` |
| Хранение | `STORE_PER_ISSUE_HOURLY`, `TAG_VALUES_PER_KEY_CAP`, `EVENT_RETENTION_DAYS`, `ISSUE_RETENTION_DAYS`, `PARTITION_AHEAD_DAYS` |

## API, Live и фронтенд

Management API определён контроллерами доменов, Pydantic-схемами и генерируемым OpenAPI. Списки issues, logs, transactions, replays и profiles используют cursor pagination с `Link`. Полная совместимость всех endpoint и сортировок Sentry не заявляется. Live API подписывается на Valkey Pub/Sub и отправляет пачки обновлений по SSE.

Расширения существующих контрактов (относительно `/api/0`):

- `GET /projects/{org}/{project}/traces/{trace_id}/`: по умолчанию прежний `scope=project`. `scope=organization` включает транзакции проектов только той же организации при прежних проверках доступа. У транзакций trace добавлены `project_slug` и `project_name`.
- `GET /projects/{org}/{project}/transactions/{transaction_id}/`: добавлен массив `insights`. Эвристики работают только по сохранённым спанам: медленный SQL от 1 с, N+1 — отличающийся `SELECT`, за которым под тем же родителем следуют не менее пяти неперекрывающихся `SELECT`, одинаковых после нормализации, с суммарной длительностью серии от 50 мс. Максимум 20 подсказок; это не эквивалент детекторам performance issues Sentry.
- `GET /organizations/{org}/releases/{version}/`: опциональный `project` — slug связанного с релизом проекта (иначе 404). Без параметра поля прежнего ответа сохраняются, `health` равен `null`; список релизов не меняется. При указанном проекте `health` содержит `sessions`, `users`, `errors`, `crashFreeSessions` и `crashFreeUsers`; а также отдельные `aggregateSessions` и `aggregateCrashed`. `errors` — сумма SDK-счётчиков ошибок индивидуальных сессий; `users` — число различных непустых `did`, кроме `[Filtered]`. Оба crash-free процента считаются только по индивидуальным сессиям; при отсутствии знаменателя процент равен `null`.
- `PUT` одиночной issue и массовое обновление принимают `resolveInNextRelease` только с `status=resolved`, а `ignoreUntil` (со смещением часового пояса) только с `status=ignored`. Прежние запросы со статусом без опций сохраняют обычную семантику и снимают дополнительное условие. При resolve in next release регрессия возможна только на новом событии с версией, впервые зарегистрированной в организации после разрешения, либо ещё не известной организации; это не сравнение semver. Временный ignore заканчивается при приёме нового события не раньше заданного срока, не по таймеру.
- API правил алертов сохраняет прежнюю форму `filters` и каналы. Для `event_frequency` значение `filters.scope=project` задаёт подсчёт по проекту; по умолчанию подсчёт по issue. `kind=uptime` не принимает непустые фильтры.

```mermaid
flowchart LR
    User["Пользователь"] --> Router["React Router · страницы"]
    Router --> UI["Блоки и компоненты · shadcn / registry"]
    UI --> Query["TanStack Query"]
    Query --> Client["openapi-fetch · сгенерированные типы"]
    Client --> API["Management API"]
    API --> Query
    API --> SSE["SSE Live"]
    SSE --> Router
```

Исходники SPA находятся в `frontend/src`. UI поддерживает `en`, `ru`, `es`, `pt-BR`, `fr`, `de` и `zh-CN`; i18next сохраняет выбор в браузере и использует английский как запасной язык. Маршруты организованы по организации и проекту. URL хранит фильтры, курсоры и выбранные объекты. Компоненты используют Shiki для кода, Recharts для графиков, registry-компоненты для trace waterfall и flamegraph, а также лениво загружаемый rrweb-player. Сборка Rsbuild попадает в `erivo/static`, FastAPI раздаёт SPA и обрабатывает прямые клиентские маршруты. В разработке `/api` проксируется на порт 8000, `PUBLIC_API_URL` позволяет указать другой origin.

## MCP

```mermaid
sequenceDiagram
    participant Agent as MCP-клиент
    participant MCP as Erivo MCP
    participant API as Management API
    participant DB as База
    Agent->>MCP: Tool call + Bearer token
    MCP->>MCP: MCP_ORG / MCP_PROJECT
    MCP->>API: HTTP с API-токеном
    API->>API: Проверка пользователя, scopes и членства
    API->>DB: Разрешённый запрос
    DB-->>API: Данные
    API-->>MCP: DTO
    MCP-->>Agent: Ограниченный контекст
```

MCP — отдельный процесс, использующий `ERIVO_URL` и `ERIVO_TOKEN`, либо Bearer из HTTP-запроса. Поддерживаются stdio, streamable HTTP и SSE. `MCP_ORG` и `MCP_PROJECT` ограничивают контекст, `MCP_ENABLE_WRITES=false` выключает регистрацию инструментов записи. `get_issue_context` агрегирует данные несколькими HTTP-запросами, ограничивает объём и исключает raw payload и вложения.

Сначала поднимите профиль single, затем создайте токен и запустите MCP:

```sh
docker compose --profile single up -d --build all
docker compose --profile single exec all python -m erivo create-token \
  --email admin@example.com --name mcp \
  --scopes org:read,project:read,project:releases,event:read,event:write
MCP_TOKEN='<token>' MCP_ORG=demo \
  docker compose --profile single --profile ai up -d --build all mcp
```

Для Lite используется `docker compose -f compose.lite.yaml exec app ...` и запуск профиля `ai`. HTTP endpoint доступен на `http://127.0.0.1:8001/mcp`. Клиент передаёт `Authorization: Bearer <token>`:

```json
{
  "mcpServers": {
    "erivo": {
      "url": "http://127.0.0.1:8001/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

Для Claude Code используется `claude mcp add --transport http erivo http://127.0.0.1:8001/mcp --header "Authorization: Bearer <token>"`. Stdio запускается командой `python -m erivo mcp --transport stdio` с `ERIVO_URL`, `ERIVO_TOKEN` и при необходимости `MCP_ORG`. Инструменты записи также требуют соответствующих scopes в API. Телеметрия является недоверенным содержимым.

## Безопасность и хранение

Аутентификация управления использует Bearer-сессии и API-токены, membership и scopes проверяются на стороне API. Пароли хэшируются Argon2, токены хранятся в хэшированном виде. Секреты alert actions шифруются `SecretBox`, ответы API возвращают признаки наличия, а не значения. Scrubber маскирует секреты до сохранения, правила PII настраиваются на проект. При `scrub.ip=true` поле `ip_address` маскируется целиком, в том числе в типизированных атрибутах SDK до извлечения их значений. Смена настроек очищает [поисковые проекции](#occurrences-и-история) и снимки outbox, но не удаляет приватные данные из ранее сохранённых payload.

Вложения и SymCache хранятся через асинхронный интерфейс FileStorage с локальным и S3-адаптерами. Для доступа к файловой системе и boto3 используется thread offloading. Локальные файлы и volume БД требуют отдельной стратегии резервного копирования.

## Проверка и открытые ограничения

Команды проверок приведены в [README](../README.md). UI smoke проверяет наличие семи вариантов в меню языка, переключение с английского на упрощённый китайский, сохранение выбора после перезагрузки и возврат к английскому. Переводы остальных локалей этот сценарий не проверяет.

SDK smoke (`scripts/sdk_check.py`) отправляет реальные envelope по DSN и проверяет сохранённые данные через management API: ошибки FastAPI, Express, браузерного JavaScript и React; связанные со спанами логи и cron check-in в FastAPI и Express; streamed spans Python и классическую транзакцию Node.js с дочерним спаном. Для React в Chromium проверяется восстановление исходной строки TSX после загрузки артефактов через sentry-cli. Smoke покрывает только используемые версии и сценарии; он не проверяет Go, Java или статистику сессий.

Ранее на одной машине без ограничений CPU/RAM скрипт `scripts/compare_profiles.py` сравнил профили на 2000 событиях и аналитическом запросе по 300 тысячам строк. В том прогоне ingest составлял 706 req/s для Lite, 653 для Pro и 679 для Pro с pg_duckdb. Аналитический запрос выполнялся за 274, 234 и 141 мс соответственно. Эти результаты отражают конкретную конфигурацию и не подтверждают нагрузочные цели.

Известные ограничения:

- Нагрузочные цели исходного ТЗ 1500 RPS / 2000 EPS и устойчивое потребление памяти требуют отдельного замера.
- PDB, PE и Breakpad не проверены реальными файлами, ELF проверен.
- Полный Sentry API, stats_v2, teams API и все варианты pagination не реализованы. Приглашение выдаётся токеном без SMTP-рассылки.
- Отдельные сроки очистки replay/profile, GC файлов и HLL ещё требуют доработки.
- Post-commit HLL, frequency и Pub/Sub best effort. Cooldown алертов не атомарен с транзакцией БД. Нужны проверки crash recovery, reclaim и сбоев внешних сервисов.
- Атрибуты source maps и artifact bundles поддерживаются частично. Нужны проверки изоляции и совместимости конкретного CLI.
- Статистика транзакций и сводка метрик вычисляются SQL по подходящим записям за выбранный период, без отсечения последних 20 тысяч. Для сводки транзакций по именам возвращаются до 50 самых частых групп, а не 50 входных записей.
- Перед внешней эксплуатацией требуется проверить настройки доверия, egress, PII, лимиты на reverse proxy, безопасную ротацию секретов и изоляцию арендаторов.
