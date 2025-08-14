#!/usr/bin/env bash
set -e

echo "Жду поднятия контейнеров..."
sleep 6

echo "Инициализирую config RS..."
docker compose exec -T mongo-config mongosh --quiet <<'EOF'
rs.initiate({_id:"cfgrs",configsvr:true,members:[{_id:0,host:"mongo-config:27017"}]})
EOF

echo "Инициализирую shard1 RS..."
docker compose exec -T shard1 mongosh --quiet <<'EOF'
rs.initiate({_id:"shard1rs",members:[{_id:0,host:"shard1:27017"}]})
EOF

echo "Инициализирую shard2 RS..."
docker compose exec -T shard2 mongosh --quiet <<'EOF'
rs.initiate({_id:"shard2rs",members:[{_id:0,host:"shard2:27017"}]})
EOF

echo "Добавляю шарды в mongos..."
docker compose exec -T mongos mongosh --quiet <<'EOF'
sh.addShard("shard1rs/shard1:27017")
sh.addShard("shard2rs/shard2:27017")
EOF

echo "Включаю шардирование базы somedb и коллекции helloDoc (hashed по age)..."
docker compose exec -T mongos mongosh --quiet <<'EOF'
use somedb
sh.enableSharding("somedb")
db.helloDoc.createIndex({age:"hashed"})
sh.shardCollection("somedb.helloDoc",{age:"hashed"})
EOF

echo "Готово."
