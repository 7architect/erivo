# Подключение SDK

## Браузер и React

В проекте откройте мастер подключения SDK. Скопируйте пример со своим DSN. Для существующего SDK замените DSN в настройках сборки и пересоберите приложение. Для проверки вызовите `Sentry.captureException(new Error("Checkout failed"))`.

## Исходный код

Задайте SENTRY_URL, SENTRY_ORG и SENTRY_PROJECT. Храните SENTRY_AUTH_TOKEN только в секретах CI. До публикации сборки выполните команды ниже. Укажите одинаковую версию в SDK и CLI. Проверьте исходную строку в карточке ошибки.

[Примеры Node, React и FastAPI](https://github.com/yaroslavlky/erivo/tree/main/examples).

```bash
sentry-cli sourcemaps inject dist
sentry-cli sourcemaps upload --release app@1 dist
```
