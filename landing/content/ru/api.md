# Справочник API

## Управление

Используйте Bearer-токен с правами org:read и project:read. [Схема OpenAPI](https://github.com/yaroslavlky/erivo/blob/main/frontend/openapi.json) описывает методы и ответы.

## Приём событий

Передайте SDK публичный DSN. Успешный ответ подтверждает запись в очередь. Проверьте результат в статистике и списке проблем. При 429 или 503 учитывайте Retry-After.

```bash
curl -fsS -H "Authorization: Bearer $ERIVO_TOKEN" "$ERIVO_URL/api/0/organizations/"
```
