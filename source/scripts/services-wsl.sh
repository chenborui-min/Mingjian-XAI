#!/usr/bin/env bash
# Invoked through service_environment.py; all binaries, cache and data stay local.
set -eu
: "${TASK_ROOT:?Project root must be provided by the Windows launcher}"
TASK_SERVICES="$TASK_ROOT/.runtime/services"
TASK_ENV="$TASK_SERVICES/linux"
export PATH="$TASK_ENV/bin:$PATH"
export LD_LIBRARY_PATH="$TASK_ENV/lib:${LD_LIBRARY_PATH:-}"
export MAMBA_ROOT_PREFIX="$TASK_ROOT/.cache/mamba"
export CONDA_PKGS_DIRS="$TASK_ROOT/.cache/mamba/pkgs"
TASK_PG="$TASK_SERVICES/postgres-data/cluster"
TASK_REDIS="$TASK_SERVICES/redis"
case "${1:-status}" in
  start)
    mkdir -p "$TASK_PG" "$TASK_REDIS"
    if [ ! -f "$TASK_PG/PG_VERSION" ]; then
      initdb -D "$TASK_PG" --encoding=UTF8 --locale=C --username=mingjian --auth=scram-sha-256 --pwfile="$TASK_SERVICES/postgres-password.txt"
    fi
    if ! pg_ctl -D "$TASK_PG" status >/dev/null 2>&1; then
      pg_ctl -D "$TASK_PG" -l "$TASK_SERVICES/postgres.log" -o "-h 127.0.0.1 -p 55432 -k '$TASK_PG'" -w start
    fi
    if ! redis-cli -p 56379 ping >/dev/null 2>&1; then
      redis-server --bind 127.0.0.1 --port 56379 --protected-mode yes --daemonize yes --appendonly yes --maxmemory-policy noeviction --dir "$TASK_REDIS" --pidfile "$TASK_REDIS/redis.pid" --logfile "$TASK_REDIS/redis.log"
    fi
    ;;
  stop)
    if pg_ctl -D "$TASK_PG" status >/dev/null 2>&1; then pg_ctl -D "$TASK_PG" -m fast -w stop; fi
    if redis-cli -p 56379 ping >/dev/null 2>&1; then redis-cli -p 56379 shutdown save; fi
    ;;
  status)
    postgres --version
    redis-server --version
    pg_ctl -D "$TASK_PG" status
    redis-cli -p 56379 ping
    ;;
  lock)
    "$TASK_ROOT/.runtime/tools/bin/micromamba" list --explicit -p "$TASK_ENV" > "$TASK_SERVICES/linux-packages-explicit.txt"
    ;;
  *) echo "Unsupported local service action" >&2; exit 2 ;;
esac
