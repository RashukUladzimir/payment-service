# Асинхронный сервис платежей

API принимает платёж, воркер обрабатывает его через RabbitMQ и отправляет результат на webhook.

## Запуск

Нужны Docker и Docker Compose. Команду необходимо выполнить из корня проекта в Linux, macOS, WSL или Git Bash.

```sh
sh ./dev.sh
```

Создавать `.env` вручную не обязательно. Если файла ещё нет, скрипт скопирует `.env.example` в `.env` и запустит стенд вместе с демонстрационным получателем webhook.


## Создание платежа

Пример для Bash, Zsh или Git Bash с настройками из шаблона.

```sh
curl -fsS http://localhost:8000/api/v1/payments \
  -H 'X-API-Key: local-demo-key' \
  -H 'Idempotency-Key: demo-payment-001' \
  -H 'Content-Type: application/json' \
  --data-binary @- <<'JSON'
{
  "amount": "1250.00",
  "currency": "RUB",
  "description": "Order 42",
  "webhook_url": "http://receiver:8080/ok"
}
JSON
```

Ответ `202 Accepted` содержит идентификатор в `data.payment_id`. Текущий статус можно получить командой:

```sh
# Необходимо подставить значение data.payment_id из ответа на POST.
PAYMENT_ID='...'
curl -fsS "http://localhost:8000/api/v1/payments/$PAYMENT_ID" \
  -H 'X-API-Key: local-demo-key'
```

При повторе того же POST с тем же `Idempotency-Key` сервис вернёт `202` и прежний `payment_id`. При изменении суммы с тем же ключом сервис вернёт `400`. Для нового платежа необходимо указать новый ключ.

Запрос также можно отправить через Swagger UI. Для этого необходимо ввести `local-demo-key` через **Authorize**. [Swagger UI](http://localhost:8000/docs)

## Отклонённый платёж и DLQ

Чтобы гарантированно получить отклонённый платёж, необходимо запустить стенд с нулевой вероятностью успеха шлюза.

```sh
GATEWAY_SUCCESS_RATE=0 sh ./dev.sh
```

Необходимо повторить POST из примера с новым ключом `Idempotency-Key: demo-payment-failed-001` и сохранить в поле `webhook_url` адрес `http://receiver:8080/ok`, чтобы получатель принял уведомление. После обработки `GET /api/v1/payments/{payment_id}` вернёт `200 OK` с `data.status: "failed"`. Следующий запуск через `sh ./dev.sh` снова возьмёт вероятность успеха из `.env`.

Для проверки DLQ необходимо отправить ещё один POST с новым ключом и указать `http://receiver:8080/fail` в поле `webhook_url`. Получатель трижды вернёт `503`. Сообщение с `attempt: 3` и `error: "HTTP 503"` появится в очереди `payments.dlq`. [Панель RabbitMQ](http://localhost:15672)

## Повторы и DLQ

При временной ошибке БД (например, таймауте или потере соединения) и при сбое доставки webhook действуют три попытки с экспоненциальной задержкой. Паузы перед второй и третьей попытками — 1 и 2 секунды соответственно.

После третьей неудачной попытки сообщение попадает в `payments.dlq`. При постоянной ошибке БД, например нарушении ограничения целостности, сообщение попадает туда сразу.
