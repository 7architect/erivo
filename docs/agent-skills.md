# Инженерные навыки Erivo

Проектные навыки доступны из checkout без установки зависимостей. Начни с [карты аудита](../.agents/skills/erivo-production-audit/SKILL.md). Примеры запросов

- `$erivo-production-audit Оцени Pro на текущем HEAD. Дай список рисков с доказательствами, без правок.`
- `$erivo-ingestion-reliability Проверь повторную доставку sampled-out события после commit.`
- `$erivo-release-gate Оцени выпуск Lite по результатам CI для этого SHA.`

Перед локальными проверками Python выполни `uv sync --locked`. Для проверки структуры при наличии Codex и PyYAML запусти

```bash
for dir in .agents/skills/erivo-*; do
    python3 "${CODEX_HOME:-$HOME/.codex}/skills/.system/skill-creator/scripts/quick_validate.py" "$dir" || exit 1
done
```

## Внешние материалы

`bash scripts/install-agent-skills.sh` загружает выбранные версии в локальный каталог `.agents/vendor/` через системный skill-installer Codex. Скрипт пропускает уже установленные каталоги с SKILL.md. Для обновления проверь diff источника и скриптов, измени SHA в [установщике](../scripts/install-agent-skills.sh) и перенеси прежнюю копию нужного каталога за пределы vendor перед повторным запуском.

Открывай `.agents/vendor/<каталог>/SKILL.md` для конкретного приёма. Эти материалы вынесены из автоподбора, поскольку часть из них предполагает отдельные коммиты, дополнительные плагины или запуск локальных серверов. Проверяй аргументы перед запуском утилит, особенно команды shell для webapp-testing. Внешние материалы не требуются для CI.

| Задача | Каталоги |
| --- | --- |
| Уточнение требований и план при сложном изменении | brainstorming, writing-plans |
| Воспроизведение, тест и подтверждение результата | systematic-debugging, test-driven-development, verification-before-completion |
| Подготовка ревью и разбор замечаний | requesting-code-review, receiving-code-review |
| Границы доверия, защитные меры и проверка исправления | security-threat-model, security-best-practices, differential-review, variant-analysis |
| Инварианты парсинга, нормализации и sampling | property-based-testing |
| Контракты API и SQL в Pro | fastapi, supabase-postgres-best-practices |
| React без Next.js, интерфейс и браузерные проверки | react-best-practices, frontend-design, web-design-guidelines, webapp-testing |
| Диагностика GitHub Actions | gh-fix-ci |

В репозитории OpenAI для задач безопасности выбраны security-threat-model и security-best-practices. Отдельный сервис Codex Security установка не подключает.
