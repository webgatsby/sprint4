#!/usr/bin/env bash
set -euo pipefail

DC=${DC:-"docker compose"}

# Имена сервисов из compose
CONFIG_PRIMARY="mongo-config"
CONFIG_OTHERS=("mongo-config-2" "mongo-config-3")

SHARD1_PRIMARY="shard1"
SHARD1_OTHERS=("shard1-2" "shard1-3")

SHARD2_PRIMARY="shard2"
SHARD2_OTHERS=("shard2-2" "shard2-3")

MONGOS_SERVICE="mongos"

wait_ping() {
  local svc=$1
  printf "⏳ Жду готовности %-15s " "$svc"
  for i in {1..90}; do
    if $DC exec -T "$svc" mongosh --quiet --eval 'db.runCommand({ping:1})' >/dev/null 2>&1; then
      echo "OK"
      return 0
    fi
    sleep 1
    printf "."
  done
  echo
  echo "❌ $svc не отвечает" >&2
  return 1
}

add_members_if_needed() {
  local primary_svc=$1
  shift
  local rs_name=$1
  shift
  local members=("$@")

  echo "➡️  Репликасет $rs_name: проверяю и добавляю недостающих членов..."

  wait_ping "$primary_svc"

  # JS-хелпер: добавить участника, если его нет
  js='
    function ensureMember(host) {
      try {
        var st = rs.status();
        var present = st.members && st.members.some(function(m){ return m.name.indexOf(host) === 0; });
        if (!present) {
          print("   + добавляю " + host);
          rs.add({host: host});
        } else {
          print("   = уже есть " + host);
        }
      } catch(e) { print(e); quit(1); }
    }
  '

  # Добавляем членов (важно: экранированные двойные кавычки в --eval)
  for host in "${members[@]}"; do
    $DC exec -T "$primary_svc" mongosh --quiet --eval "$js; ensureMember(\"$host:27017\")" >/dev/null
  done

  # Простая схема приоритетов: первый член = priority:2
  $DC exec -T "$primary_svc" mongosh --quiet <<'EOF' >/dev/null
var cfg = rs.conf();
if (cfg && cfg.members) {
  cfg.members.forEach(function(m,i){ m.priority = (i===0)?2:1; });
  try { rs.reconfig(cfg, {force:false}); } catch(e) {}
}
EOF

  echo "✅ Репликасет $rs_name приведён к целевому составу."
}

echo "=== Проверяю готовность всех сервисов ==="
services=(
  "$CONFIG_PRIMARY" "${CONFIG_OTHERS[@]}"
  "$SHARD1_PRIMARY" "${SHARD1_OTHERS[@]}"
  "$SHARD2_PRIMARY" "${SHARD2_OTHERS[@]}"
  "$MONGOS_SERVICE"
)
for s in "${services[@]}"; do
  if ! $DC ps --services | grep -qx "$s"; then
    echo "⚠️  Сервис $s не найден — пропускаю."
    continue
  fi
  wait_ping "$s" || true
done

# === Config RS ===
if $DC ps --services | grep -qx "$CONFIG_PRIMARY"; then
  add_members_if_needed "$CONFIG_PRIMARY" "cfgrs" "${CONFIG_OTHERS[@]}"
else
  echo "⚠️  $CONFIG_PRIMARY не найден — пропускаю config RS"
fi

# === Shard1 RS ===
if $DC ps --services | grep -qx "$SHARD1_PRIMARY"; then
  add_members_if_needed "$SHARD1_PRIMARY" "shard1rs" "${SHARD1_OTHERS[@]}"
else
  echo "⚠️  $SHARD1_PRIMARY не найден — пропускаю shard1"
fi

# === Shard2 RS ===
if $DC ps --services | grep -qx "$SHARD2_PRIMARY"; then
  add_members_if_needed "$SHARD2_PRIMARY" "shard2rs" "${SHARD2_OTHERS[@]}"
else
  echo "⚠️  $SHARD2_PRIMARY не найден — пропускаю shard2"
fi

echo "=== Итог ==="
$DC exec -T "$CONFIG_PRIMARY" mongosh --quiet --eval 'printjson(rs.status().members.map(m=>({name:m.name,state:m.stateStr})))' || true
$DC exec -T "$SHARD1_PRIMARY" mongosh --quiet --eval 'printjson(rs.status().members.map(m=>({name:m.name,state:m.stateStr})))' || true
$DC exec -T "$SHARD2_PRIMARY" mongosh --quiet --eval 'printjson(rs.status().members.map(m=>({name:m.name,state:m.stateStr})))' || true

echo "=== sh.status() через mongos ==="
$DC exec -T "$MONGOS_SERVICE" mongosh --quiet --eval 'sh.status()' >/dev/null || true

echo "🎉 Готово."
