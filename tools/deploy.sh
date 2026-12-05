#!/bin/sh
# Установка «Коммуналки» в Home Assistant OS. Выполняется В ХОСТОВОЙ ОС HAOS (там, где есть docker и hassio_cli):
#   1) на ПК:  tar --exclude=__pycache__ -czf kommunalka.tgz -C custom_components kommunalka
#   2) положить архив в <конфиг HA>/kommunalka_tools/kommunalka.tgz (или указать путь первым аргументом)
#   3) в HAOS: sh deploy.sh [архив]
# Прежняя папка (если была) — в $KOMMUNALKA_BACKUP/<дата>/kommunalka_before_<ЧЧММ>. Если `ha core check`
# не прошёл — откат и без перезапуска. Перезапуск HA только при успешной проверке.
CFG=${HA_CONFIG:-/mnt/data/supervisor/homeassistant}
CC=$CFG/custom_components
STAGE=${KOMMUNALKA_STAGE:-$CFG/kommunalka_tools}
BACKUP=${KOMMUNALKA_BACKUP:-$STAGE/backup}
TGZ=${1:-$STAGE/kommunalka.tgz}
DAY=$(date +%Y%m%d)
BK=$BACKUP/$DAY/kommunalka_before_$(date +%H%M)

[ -f "$TGZ" ] || { echo "нет архива $TGZ"; exit 1; }
if [ -d "$CC/kommunalka" ]; then
  mkdir -p "$BACKUP/$DAY"
  cp -a "$CC/kommunalka" "$BK" || exit 1
  echo "копия прежней версии: $BK"
  rm -rf "$CC/kommunalka"
fi
tar -xzf "$TGZ" -C "$CC" || exit 1
rm -f "$TGZ"
grep -o '"version": "[^"]*"' "$CC/kommunalka/manifest.json"
if docker exec hassio_cli ha core check; then
  docker exec hassio_cli ha core restart && echo "ПЕРЕЗАПУСК ОК"
else
  echo "core check НЕ прошёл — откат"
  rm -rf "$CC/kommunalka"
  [ -d "$BK" ] && cp -a "$BK" "$CC/kommunalka"
  exit 1
fi
