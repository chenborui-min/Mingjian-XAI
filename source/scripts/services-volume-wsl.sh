#!/usr/bin/env bash
# WSL root is needed only for this project-local loop mount, not for PostgreSQL.
set -eu
: "${TASK_ROOT:?Project root is required}"
TASK_SERVICES="$TASK_ROOT/.runtime/services"
TASK_VOLUME="$TASK_SERVICES/postgres-volume.img"
TASK_MOUNT="$TASK_SERVICES/postgres-data"
case "$(realpath "$TASK_SERVICES")" in "$TASK_ROOT"/*) ;; *) exit 2 ;; esac
mkdir -p "$TASK_MOUNT"
if [ ! -f "$TASK_VOLUME" ]; then
  truncate -s 1G "$TASK_VOLUME"
  /sbin/mkfs.ext4 -F -q "$TASK_VOLUME"
fi
if ! mountpoint -q "$TASK_MOUNT"; then
  mount -o loop,nosuid,nodev "$TASK_VOLUME" "$TASK_MOUNT"
fi
chown 1000:1000 "$TASK_MOUNT"
chmod 700 "$TASK_MOUNT"
