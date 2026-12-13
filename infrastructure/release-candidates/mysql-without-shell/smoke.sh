set -eu

mkdir -m 700 /tmp/aqs-mysql
socket=/tmp/aqs-mysql/mysql.sock
export MYSQL_ROOT_PASSWORD=fixture-only-m16
server_pid=

cleanup() {
    if [ -n "$server_pid" ]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
}
trap cleanup EXIT

sql() {
    MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --socket="$socket" --user=root \
        --batch --skip-column-names "$@"
}

docker-entrypoint.sh mysqld --skip-networking --socket="$socket" \
    --pid-file=/tmp/aqs-mysql/mysql.pid --innodb-buffer-pool-size=64M \
    --innodb-redo-log-capacity=32M --performance-schema=OFF --skip-log-bin \
    >/tmp/aqs-mysql.log 2>&1 &
server_pid=$!

for attempt in $(seq 1 120); do
    if [ "$(cat "/proc/$server_pid/comm" 2>/dev/null || true)" = mysqld ] \
        && sql -e 'SELECT 1' >/dev/null 2>&1; then
        break
    fi
    if ! kill -0 "$server_pid" 2>/dev/null; then
        tail -n 15 /tmp/aqs-mysql.log >&2
        exit 1
    fi
    sleep 0.25
done

MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqladmin --socket="$socket" --user=root --silent ping
sql -e 'CREATE DATABASE fixture; CREATE TABLE fixture.events (id INT PRIMARY KEY, payload VARCHAR(16)); INSERT INTO fixture.events VALUES (1, "synthetic"); CREATE DATABASE recovered;'
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump --socket="$socket" --user=root \
    --single-transaction fixture > /tmp/fixture.sql
sql recovered < /tmp/fixture.sql
[ "$(sql -e 'SELECT payload FROM recovered.events WHERE id=1')" = synthetic ]
MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqladmin --socket="$socket" --user=root shutdown
wait "$server_pid"
server_pid=
printf '%s\n' 'PASS MySQL startup, health, logical dump and restore without MySQL Shell'
