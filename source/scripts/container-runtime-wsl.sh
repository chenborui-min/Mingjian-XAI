#!/usr/bin/env bash
# Local validation runtime only: no system installation or daemon service.
set -eu
: "${TASK_ROOT:?Project root required}"
TASK_TOOLS="$TASK_ROOT/.runtime/tools"
TASK_VOLUME="$TASK_ROOT/.runtime/services/container-volume.img"
TASK_MOUNT="$TASK_ROOT/.runtime/c"
TASK_DRIVER=${TASK_DRIVER:-vfs}
if [ "$TASK_DRIVER" = overlay2 ]; then
  TASK_SOCKET="$TASK_MOUNT/o.sock"
  TASK_DATA="$TASK_MOUNT/overlay28"
  TASK_EXEC="$TASK_MOUNT/o28"
  TASK_PIDFILE="$TASK_MOUNT/overlay.pid"
  TASK_NAMESPACE=mjo
else
  TASK_SOCKET="$TASK_MOUNT/d.sock"
  TASK_DATA="$TASK_MOUNT/data28"
  TASK_EXEC="$TASK_MOUNT/r28"
  TASK_PIDFILE="$TASK_MOUNT/dockerd.pid"
  TASK_NAMESPACE=mjv
fi
mkdir -p "$TASK_MOUNT"
case "$(realpath "$TASK_MOUNT")" in "$TASK_ROOT"/*) ;; *) exit 2 ;; esac
if [ ! -f "$TASK_VOLUME" ]; then
  truncate -s 32G "$TASK_VOLUME"
  /sbin/mkfs.ext4 -F -q "$TASK_VOLUME"
fi
if mountpoint -q "$TASK_ROOT/.runtime/services/container-data"; then
  umount "$TASK_ROOT/.runtime/services/container-data"
fi
if ! mountpoint -q "$TASK_MOUNT"; then mount -o loop,nosuid,nodev "$TASK_VOLUME" "$TASK_MOUNT"; fi
if [ -f "$TASK_PIDFILE" ]; then
  TASK_PID=$(cat "$TASK_PIDFILE")
  case "$TASK_PID" in ''|*[!0-9]*) exit 2 ;; esac
  if [ -r "/proc/$TASK_PID/cmdline" ]; then
    TASK_COMMAND=$(tr '\0' ' ' < "/proc/$TASK_PID/cmdline")
    case "$TASK_COMMAND" in *"$TASK_SOCKET"*) kill -TERM "$TASK_PID" ;; *) echo "Unexpected daemon identity" >&2; exit 2 ;; esac
    for attempt in $(seq 1 30); do
      if ! kill -0 "$TASK_PID" 2>/dev/null; then break; fi
      sleep 1
    done
  fi
fi
if [ ! -x "$TASK_TOOLS/docker/dockerd" ]; then
  tar -xzf "$TASK_TOOLS/docker-28-static.tgz" -C "$TASK_TOOLS"
fi
"$TASK_TOOLS/docker/dockerd" --version | grep -q '28\.5\.2' || { echo "Unexpected project Docker binary version" >&2; exit 2; }
chmod +x "$TASK_TOOLS/docker-compose"
export PATH="$TASK_TOOLS/docker:$PATH"
export DOCKER_HOST="unix://$TASK_SOCKET"
export DOCKER_CONFIG="$TASK_ROOT/.runtime/docker-config"
mkdir -p "$DOCKER_CONFIG/cli-plugins" "$TASK_EXEC"
ln -sf "$TASK_TOOLS/docker-compose" "$DOCKER_CONFIG/cli-plugins/docker-compose"
if [ ! -f "$DOCKER_CONFIG/verification-daemon.json" ]; then
  printf '%s\n' '{}' > "$DOCKER_CONFIG/verification-daemon.json"
fi
if [ ! -f "$DOCKER_CONFIG/verification-containerd.toml" ]; then
  printf '%s\n' 'version = 2' 'disabled_plugins = ["io.containerd.grpc.v1.cri"]' > "$DOCKER_CONFIG/verification-containerd.toml"
fi
# Use a separate containerd socket and namespaces; never adopt the distribution's
# existing containerd or /etc/docker/daemon.json configuration.
if ! ctr --address "$TASK_MOUNT/c.sock" version >/dev/null 2>&1; then
  mkdir -p "$TASK_MOUNT/cdata" "$TASK_MOUNT/cstate"
  nohup containerd --config "$DOCKER_CONFIG/verification-containerd.toml" --address "$TASK_MOUNT/c.sock" --root "$TASK_MOUNT/cdata" --state "$TASK_MOUNT/cstate" > "$TASK_ROOT/.runtime/logs/containerd.log" 2>&1 </dev/null &
  echo $! > "$TASK_MOUNT/containerd.pid"
  for attempt in $(seq 1 40); do
    if ctr --address "$TASK_MOUNT/c.sock" version >/dev/null 2>&1; then break; fi
    sleep 1
  done
fi
if ! docker info >/dev/null 2>&1; then
  nohup dockerd --config-file "$DOCKER_CONFIG/verification-daemon.json" --host "$DOCKER_HOST" --data-root "$TASK_DATA" --exec-root "$TASK_EXEC" --pidfile "$TASK_PIDFILE" --containerd "$TASK_MOUNT/c.sock" --containerd-namespace "$TASK_NAMESPACE" --containerd-plugins-namespace "${TASK_NAMESPACE}p" --storage-driver "$TASK_DRIVER" --bridge none --iptables=false --ip6tables=false --ip-forward=false --ip-masq=false > "$TASK_ROOT/.runtime/logs/dockerd-$TASK_DRIVER.log" 2>&1 </dev/null &
  for attempt in $(seq 1 40); do
    if docker info >/dev/null 2>&1; then break; fi
    sleep 1
  done
fi
docker version
docker compose version
