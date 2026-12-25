#!/bin/sh
set -e

mkdir -p /app/backend/logs /app/backend/db

python manage.py migrate --noinput >/dev/null
python cli/create_init_user.py >/dev/null

python manage.py retry_gateway_revocations &
retry_pid=$!
python manage.py monitor_account_health &
health_pid=$!
python manage.py monitor_account_usage &
usage_pid=$!
python manage.py withdraw_official_shares &
sharing_pid=$!
python manage.py runserver 0.0.0.0:8000 --noreload >/dev/null &
server_pid=$!
python model_router/native_proxy.py &
model_router_pid=$!
shutdown() {
    result=$?
    trap - INT TERM EXIT
    kill "$retry_pid" "$health_pid" "$usage_pid" "$sharing_pid" "$server_pid" "$model_router_pid" 2>/dev/null || true
    wait || true
    exit "$result"
}
trap shutdown EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
while kill -0 "$retry_pid" 2>/dev/null && kill -0 "$health_pid" 2>/dev/null && kill -0 "$usage_pid" 2>/dev/null && kill -0 "$sharing_pid" 2>/dev/null && kill -0 "$server_pid" 2>/dev/null && kill -0 "$model_router_pid" 2>/dev/null; do
    sleep 1
done
exit 1
