# Диагностика

## Нет событий

Проверьте доступность PUBLIC_URL с устройства отправителя. В контейнере localhost указывает на сам контейнер. Проверьте ключ, окружение и отправку буфера SDK. Для 413 проверьте лимиты размера, для 503 проверьте очередь.

## Восстановление

Изучите логи и очередь ошибок. После устранения причины выполните внутри worker `python -m erivo.domains.ingest.recovery replay STREAM_ID`. Проверьте результат перед продолжением.

```bash
docker compose logs --tail 100 worker
docker compose exec worker python -m erivo.domains.ingest.recovery list --limit 20
```
