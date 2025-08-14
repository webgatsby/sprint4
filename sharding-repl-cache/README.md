# pymongo-api

## Как запустить

Запускаем mongodb и приложение

```shell
docker compose up -d
```

Добавляем шардирование

```shell
./scripts/mongo-sharding-init.sh
```


Заполняем mongodb данными

```shell
./scripts/mongo-init.sh
```

Добавляем реплицирование

```shell
./scripts/mongo-scale-3rs.sh
```

Проверяем вызовом метода users
```shell
URL=http://localhost:8080/helloDoc/users

for i in 1 2 3; do
  curl -s -o /dev/null -w "try $i: %{time_total}s\n" "$URL"
done
```

## Как проверить

### Если вы запускаете проект на локальной машине

Откройте в браузере http://localhost:8080

### Если вы запускаете проект на предоставленной виртуальной машине

Узнать белый ip виртуальной машины

```shell
curl --silent http://ifconfig.me
```

Откройте в браузере http://<ip виртуальной машины>:8080

## Доступные эндпоинты

Список доступных эндпоинтов, swagger http://<ip виртуальной машины>:8080/docs