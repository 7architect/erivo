# Первая ошибка

Запустите Erivo локально, подключите приложение и убедитесь, что ошибка появилась в списке. Для публичного сервера начните с [руководства по эксплуатации](production/).

## Запуск Lite

Установите Git, Docker Engine и Docker Compose v2. Следующие команды запустят сервис на локальном интерфейсе.

```bash
git clone https://github.com/yaroslavlky/erivo.git
cd erivo
docker compose -f compose.lite.yaml up -d --build
curl -fsS http://localhost:8000/health/ready
```

Дождитесь ответа `{"status":"ok"}`. Откройте `http://localhost:8000`, зарегистрируйтесь и создайте организацию. В разделе **Проекты** создайте проект Python и скопируйте публичный DSN. Позже его можно найти в настройках ключей проекта.

## Отправка исключения

В виртуальном окружении Python на том же компьютере замените пример DSN полным значением из интерфейса, включая номер проекта.

```bash
python -m pip install sentry-sdk
export SENTRY_DSN='http://PUBLIC_KEY@localhost:8000/1'
python - <<'PY'
import os
import sentry_sdk

sentry_sdk.init(dsn=os.environ["SENTRY_DSN"], environment="test", release="shop@1")
try:
    raise ValueError("Order total is missing")
except ValueError:
    print(sentry_sdk.capture_exception())
sentry_sdk.flush(timeout=5)
PY
```

## Проверка результата

Откройте раздел **Ошибки**, выберите проект и найдите `Order total`. Проверьте стек, релиз и окружение. Повторите команду и проверьте, что счётчик этой ошибки увеличился. Если события нет, откройте [диагностику](troubleshooting/).

> В Lite очередь хранится в памяти. При перезапуске возможна потеря необработанных событий. Завершив тест, выполните `docker compose -f compose.lite.yaml down`. Том SQLite сохранится.
