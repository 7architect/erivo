# Kubernetes Job для AutoFix

Эти манифесты выделяют среду для одноразовых запусков. Установка Erivo, выпуск TLS-сертификата шлюза и сборка образов выполняются отдельно. Контракт описан в [документации адаптера](../../docs/autofix/kubernetes.md).

## Автоматическая установка из настроек проекта

Администратору Erivo нужны два поля — файл kubeconfig и имя выделенного namespace. Используйте новое имя, например `erivo-team-a`. Подключение создаётся в настройках проекта → AutoFix → Kubernetes. Доступ ограничен суперпользователем Erivo с правом `project:admin`, поскольку файл определяет адрес API, доверенный CA и права на создание ресурсов.

Поддерживается kubeconfig v1 в YAML или JSON до 64 КиБ с выбранным контекстом, HTTPS и токеном ServiceAccount. Файл не должен содержать клиентские ключи, клиентские сертификаты, ссылки на файлы, exec, proxy, impersonation или отключение TLS. Для общедоступного доверенного CA поле `certificate-authority-data` можно опустить.

```yaml
apiVersion: v1
kind: Config
current-context: erivo
clusters:
  - name: target
    cluster:
      server: https://kubernetes.example.org:6443
      certificate-authority-data: <base64-encoded-CA-certificate>
contexts:
  - name: erivo
    context:
      cluster: target
      user: installer
users:
  - name: installer
    user:
      token: <service-account-token>
```

Erivo проверяет реальную личность через SelfSubjectReview. Имя пользователя в файле произвольное. Применяются следующие ограничения.

- Уже существующий установочный ServiceAccount должен иметь [права на подготовку ресурсов](../../docs/autofix/kubernetes.md#права-для-первичной-настройки-и-границы-песочницы). Erivo не выдаёт ему дополнительных полномочий. Не используйте kubeconfig администратора кластера.
- Установочный токен, сервер и CA сохраняются в БД в зашифрованном виде. При истечении токена нужно повторно подключиться с новым файлом. Срок действия рабочего токена, запрашиваемого через TokenRequest, составляет 600 секунд. Этот токен автоматически обновляется и используется для управления Job.
- Контейнеры запускаются с отдельным ServiceAccount без монтирования токена. Пробная Job проверяет UID, файловую систему и отсутствие токена в Pod. Проверка может занять несколько минут. Ошибка не приводит к использованию другого кластера. Статус «Готово» относится к Kubernetes. Отдельно проверьте работу модели, доступ к шлюзу и GitHub.
- При настройке API передайте тот же `AUTOFIX_GATEWAY_URL`, что и планировщику. Для адреса Kubernetes Service вида `name.namespace.svc.cluster.local` Erivo разрешает указанный TCP-порт к Pod с меткой `app.kubernetes.io/name=erivo-autofix-gateway` в этом namespace. Для внешнего адреса разрешаются отдельные IP, полученные при подключении. При изменении IP обновите политику через администратора кластера или подключите новый namespace. При отсутствии URL используется правило из шаблона ниже.
- Манифесты проверяются на соответствие проекту. Если namespace принадлежит другой установке, создан вручную или имеет несовместимые политики, подключите новый. При сбое создания можно повторить попытку в том же автоматически созданном namespace. Erivo не удаляет существующие ресурсы при сбое.

## Ручной вариант для глобального подключения

Этот раздел относится только к проектам без индивидуального подключения. При подключении через интерфейс пропустите его. Для операций AutoFix нужен токен ServiceAccount, в том числе при чтении из файла на сервере.


Проверьте текущий контекст и создайте **новый** namespace. При ошибке создания убедитесь, что пространство имён принадлежит этой установке AutoFix. Политики и квоты повлияют на другие приложения в том же namespace.

```sh
kubectl config current-context
kubectl create -f deploy/autofix/namespace.yaml
kubectl apply -f deploy/autofix/runtime.yaml
```

Для иного namespace замените `erivo-autofix` в полях namespace, в имени объекта Namespace и в настройке `AUTOFIX_NAMESPACE`. Имена служебных учётных записей, метки и селекторы сохраните.

Для проверки ролей из-под администратора с правом impersonation выполните следующие команды. Воркеру разрешено создавать Job, а оба запроса к Secrets должны вернуть `no`.

```sh
worker=system:serviceaccount:erivo-autofix:erivo-autofix-worker
runner=system:serviceaccount:erivo-autofix:erivo-autofix-runner
kubectl auth can-i create jobs.batch --as="$worker" -n erivo-autofix
kubectl auth can-i get secrets --as="$worker" -n erivo-autofix
kubectl auth can-i get secrets --as="$runner" -n erivo-autofix
```

Пробная задача с публичным BusyBox проверяет UID, отсутствие токена Kubernetes, ограничения файловой системы и запись во временный том. Воркер может создать эту задачу. Для ожидания статуса, просмотра логов и диагностики используйте учётную запись оператора.

```sh
kubectl create --as="$worker" -f deploy/autofix/smoke.yaml
kubectl wait -n erivo-autofix --for=condition=complete job/erivo-autofix-smoke --timeout=150s
kubectl logs -n erivo-autofix job/erivo-autofix-smoke
kubectl delete -n erivo-autofix job/erivo-autofix-smoke --ignore-not-found
```

Ожидаемый вывод контейнера — `erivo-autofix-smoke-ok`. Без явного удаления объект очищается через пять минут после завершения. Этот сценарий не проверяет сетевую политику, Hermes, шлюз, провайдера или публикацию PR.

## Подключение приложения

Назначьте `erivo-autofix-worker` только процессу, который управляет заданиями. Внешний процесс получает адрес API, путь к CA и путь к файлу ротируемого токена этой роли через `AUTOFIX_KUBE_API`, `AUTOFIX_CA_FILE` и `AUTOFIX_TOKEN_FILE`. Полный kubeconfig администратора приложению не требуется.

Пример конфигурации с условными адресами и digest для замены после сборки образов из [autofix-runner](../../autofix-runner/).

```dotenv
AUTOFIX_NAMESPACE=erivo-autofix
AUTOFIX_GATEWAY_URL=https://gateway.example.org:8443/internal/autofix
AUTOFIX_PROFILES={"python-313":{"agent_image":"registry.example.org/agent@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","checks_image":"registry.example.org/checks@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}
```

Профиль может задавать лимиты контейнера через строковые значения `cpu_millis` (250–8000, по умолчанию 2000), `memory_mib` (256–8192, по умолчанию 2048) и `disk_mib` (64–8192, по умолчанию 1024). Временный том в памяти ограничен четвертью лимита памяти. Запросы ресурсов на один Pod составляют 250m CPU, 256 MiB памяти и 64 MiB временного хранилища.

Шлюз должен быть доступен по HTTPS из обоих образов с доверенным сертификатом. NetworkPolicy разрешает исполнителю DNS через kube-dns и трафик к Pod с меткой `app.kubernetes.io/name=erivo-autofix-gateway` в том же namespace на TCP 8443. Проверьте поддержку политик в CNI, доступ к DNS и шлюзу, а также отказ в исходящих соединениях к другим адресам. При NodeLocal DNS или внешнем шлюзе укажите соответствующие адреса в разрешающих правилах. Для недоверенного кода задайте изолированную `AUTOFIX_RUNTIME_CLASS`, которую поддерживает кластер.

В выделенном namespace не храните посторонние секреты. Установите на стороне кластера политику допуска по образам, томам и service accounts. Право создавать Job позволяет косвенно запускать Pod. Краткоживущий токен шлюза виден в описании Pod и Job, поэтому ограничьте доступ к объектам и журналам API. Проверьте, что общая квота namespace покрывает выбранное число одновременных задач.

## Диагностика

Если пробный Job не завершился, проверьте его события и статус Pod. Не передавайте журналы с секретами. Для рабочих заданий избегайте вывода полного манифеста и переменных окружения.

```sh
kubectl get pods -n erivo-autofix -l job-name=erivo-autofix-smoke
kubectl get events -n erivo-autofix --sort-by=.metadata.creationTimestamp
kubectl get resourcequota -n erivo-autofix
```

## Утилита подключения

Из корня репозитория выполните команды с существующим kubeconfig. Нужны Bash, kubectl и curl. Утилита не копирует секреты и не меняет текущий контекст.

```sh
export KUBECONFIG=/path/to/dev-config.yaml
scripts/autofix-cluster probe
scripts/autofix-cluster install
scripts/autofix-cluster smoke
scripts/autofix-cluster status
```

Команда install создаёт только namespace erivo-autofix и его ресурсы. При конфликте с чужим namespace скрипт остановится. Команда smoke создаёт пробную задачу без исходного кода и учётных данных. Для дев-сервера можно явно вызвать `scripts/autofix-cluster --insecure-dev probe`. В таком режиме сервер не удостоверяется по сертификату. Утилита сначала проверяет ответ /version без учётных данных. Эта проверка отсеивает недоступные адреса и ошибки прокси, но не защищает от подмены сервера. Настройки TLS самого приложения не меняются.
