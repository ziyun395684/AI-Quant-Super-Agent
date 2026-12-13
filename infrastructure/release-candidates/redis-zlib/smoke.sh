set -eu

socket=/tmp/aqs-redis.sock
fixture_token=fixture-only-m16
server_pid=

cleanup() {
    if [ -n "$server_pid" ]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
}
trap cleanup EXIT

call() {
    REDISCLI_AUTH="$fixture_token" redis-cli --raw -s "$socket" "$@"
}

start() {
    redis-server --port 0 --unixsocket "$socket" --dir /data \
        --appendonly yes --appendfsync always --maxmemory 16mb \
        --maxmemory-policy noeviction --requirepass "$fixture_token" \
        >/tmp/aqs-redis.log 2>&1 &
    server_pid=$!
    for attempt in $(seq 1 50); do
        if [ "$(call ping 2>/dev/null || true)" = PONG ]; then
            return
        fi
        sleep 0.1
    done
    printf '%s\n' 'Redis fixture did not become ready' >&2
    exit 1
}

start
case "$(redis-cli --raw -s "$socket" ping)" in
    NOAUTH*) ;;
    *) exit 1 ;;
esac
[ "$(call config get maxmemory-policy | tail -n 1)" = noeviction ]
[ "$(call config get appendonly | tail -n 1)" = yes ]
[ "$(call xadd fixture-stream 1-0 event fixture)" = 1-0 ]
[ "$(call xgroup create fixture-stream fixture-group 0)" = OK ]
call xreadgroup group fixture-group worker-a count 1 streams fixture-stream '>' | grep -Fx '1-0'
call shutdown nosave
wait "$server_pid"
server_pid=

start
[ "$(call xlen fixture-stream)" = 1 ]
[ "$(call xpending fixture-stream fixture-group | head -n 1)" = 1 ]
call xautoclaim fixture-stream fixture-group worker-b 0 0-0 count 1 | grep -Fx '1-0'
[ "$(call xack fixture-stream fixture-group 1-0)" = 1 ]
printf '%s\n' 'PASS auth, AOF restart, stream pending handoff, noeviction'
