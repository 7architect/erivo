# Получение ошибок через API

Через API можно собрать отчёт или подключить внутренний инструмент. Для примера нужны curl, организация с проектом и токен с правами на чтение.

## Создайте токен

Откройте **Аккаунт → API-токены**. Укажите небольшой срок действия и выдайте только необходимые права.

| Запрос | Право |
| --- | --- |
| Список организаций | `org:read` |
| Список проектов | `project:read` |
| Чтение ошибок и событий | `event:read` |

Передайте токен в переменную окружения `ERIVO_TOKEN` через хранилище секретов. DSN проекта подходит только для отправки данных из SDK.

## Найдите короткое имя организации

```bash
ERIVO_URL=http://localhost:8000
curl -fsS -H "Authorization: Bearer $ERIVO_TOKEN" \
  "$ERIVO_URL/api/0/organizations/"
```

В полученном массиве JSON найдите поле `slug`. Подставьте его значение вместо `shop`.

```bash
ORG=shop
curl -fsS -H "Authorization: Bearer $ERIVO_TOKEN" \
  "$ERIVO_URL/api/0/organizations/$ORG/projects/"
```

## Найдите самые частые ошибки

```bash
curl -fsS -G -H "Authorization: Bearer $ERIVO_TOKEN" \
  --data-urlencode 'query=is:unresolved' --data 'sort=freq' --data 'limit=10' \
  "$ERIVO_URL/api/0/organizations/$ORG/issues/"
```

Проверьте поля `title`, `count` и `lastSeen`. Пустой массив означает, что среди доступных вам ошибок нет подходящих. Передайте `query=`, чтобы включить все статусы. Для постраничной выборки добавьте `-i` к curl и используйте следующий курсор из заголовка `Link`, пока есть результаты. Передавайте токен только своему серверу Erivo.

При HTTP 401 проверьте срок действия токена. При 403 проверьте выданные права и доступ пользователя. Отзовите токен после отключения интеграции.

[Схема OpenAPI](https://github.com/yaroslavlky/erivo/blob/main/frontend/openapi.json) · [Настройка MCP](https://github.com/yaroslavlky/erivo/blob/main/docs/architecture.md#mcp)
