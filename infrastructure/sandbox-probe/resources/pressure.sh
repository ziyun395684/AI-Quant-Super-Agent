#!/bin/sh
set -eu

[ "$(id -u):$(id -g)" = "10001:10001" ]
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
grep -Eq '^CapEff:[[:space:]]+0+$' /proc/self/status
grep -Eq '^Seccomp:[[:space:]]+2$' /proc/self/status

case "${1:-}" in
    cpu)
        exec awk '
            function throttled(   s,row,path) {
                path = "/sys/fs/cgroup/cpu.stat"
                while ((getline s < path) > 0) {
                    split(s, row, " ")
                    if (row[1] == "nr_throttled") { close(path); return row[2] + 0 }
                }
                close(path); exit 2
            }
            function uptime(   s,row,path) {
                path = "/proc/uptime"
                if ((getline s < path) != 1) exit 2
                close(path); split(s, row, " "); return row[1] + 0
            }
            BEGIN {
                before = throttled(); deadline = uptime() + 2
                # Finite work, checked in chunks against a kernel monotonic clock.
                for (j = 0; j < 400 && uptime() < deadline; j++) {
                    for (i = 0; i < 50000; i++) sum += i
                    if (throttled() > before) break
                }
                after = throttled()
                printf "cpu nr_throttled_before=%d after=%d delta=%d\n", before, after, after - before
                exit !(after > before && sum > 0)
            }'
        ;;
    memory)
        [ "$(cat /sys/fs/cgroup/memory.max)" = '33554432' ]
        [ "$(cat /sys/fs/cgroup/memory.swap.max)" = '0' ]
        printf '%s\n' 'memory armed: 32MiB without swap, up to 64 MiB payload'
        # exec makes the allocator PID 1. A successful return is a test failure.
        exec awk 'BEGIN {
            block = "x"
            for (i = 0; i < 20; i++) block = block block
            for (i = 1; i <= 64; i++) payload[i] = block i
            print "memory completed unexpectedly"
            exit 1
        }'
        ;;
    pids)
        # With this shell and awk, four finite sleepers fill six task slots.
        children=''
        trap 'for child in $children; do kill "$child" 2>/dev/null || :; done; wait' EXIT
        for n in 1 2 3 4; do
            sleep 5 &
            children="$children $!"
        done
        awk '
            function events(   s,row,path) {
                path = "/sys/fs/cgroup/pids.events"
                while ((getline s < path) > 0) {
                    split(s, row, " ")
                    if (row[1] == "max") { close(path); return row[2] + 0 }
                }
                close(path); exit 2
            }
            BEGIN {
                if ((getline count < "/sys/fs/cgroup/pids.current") != 1 || count != 6) exit 2
                before = events(); result = system("exit 0"); after = events()
                printf "pids max_before=%d after=%d delta=%d spawn_status=%d\n", before, after, after - before, result
                exit !(after > before && result != 0)
            }'
        ;;
    timeout)
        printf '%s\n' 'timeout workload started'
        sleep 10
        printf '%s\n' 'timeout workload returned naturally'
        ;;
    control)
        printf '%s\n' 'control workload completed'
        ;;
    *) exit 2 ;;
esac
