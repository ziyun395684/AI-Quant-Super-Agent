#!/bin/sh
set -eu

fail() {
    printf 'FAIL %s\n' "$1" >&2
    exit 1
}

[ "$(id -u):$(id -g)" = "10001:10001" ] || fail 'non-root workload identity'
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status || fail 'no-new-privileges'
grep -Eq '^CapEff:[[:space:]]+0+$' /proc/self/status || fail 'effective capabilities'
grep -Eq '^Seccomp:[[:space:]]+2$' /proc/self/status || fail 'no seccomp filter present'
printf '%s\n' 'PASS uid/gid=10001:10001, no new privileges, CapEff=0, seccomp filter'

# A none-network namespace may have its own loopback, never a non-loopback interface.
awk 'NR > 2 && $1 != "lo:" { exit 1 }' /proc/net/dev || fail 'unexpected interface'
awk 'NR > 1 { exit 1 }' /proc/net/route || fail 'unexpected IPv4 route'
printf '%s\n' 'PASS no non-loopback interface or IPv4 route'

for path in /var/run/docker.sock /run/secrets /.secrets /mnt/c /host_mnt; do
    [ ! -e "$path" ] || fail "unexpected path: $path"
done
printf '%s\n' 'PASS no socket, secret directory or conventional Windows host paths'

# Confirm the root is an actual read-only mount, not just protected by file mode.
awk '$2 == "/" && $4 ~ /(^|,)ro(,|$)/ { found = 1 } END { exit !found }' /proc/mounts \
    || fail 'root mount is not read-only'
if touch /aqs-write-denied 2>/dev/null; then fail 'root write unexpectedly succeeded'; fi
awk '$2 == "/tmp" && $3 == "tmpfs" && $4 ~ /(^|,)noexec(,|$)/ &&
     $4 ~ /(^|,)nosuid(,|$)/ && $4 ~ /(^|,)nodev(,|$)/ &&
     $4 ~ /(^|,)size=65536k(,|$)/ { found = 1 }
     END { exit !found }' /proc/mounts || fail 'tmpfs flags or 64MiB limit missing'
touch /tmp/aqs-write-probe
printf '%s\n' 'PASS root mount read-only; writable tmpfs bounded and noexec/nosuid/nodev'

[ "$(cat /sys/fs/cgroup/memory.max)" = '536870912' ] || fail '512 MiB memory limit'
[ "$(cat /sys/fs/cgroup/memory.swap.max)" = '0' ] || fail 'swap not disabled for the workload'
[ "$(cat /sys/fs/cgroup/pids.max)" = '64' ] || fail 'PID limit'
[ "$(cat /sys/fs/cgroup/cpu.max)" = '100000 100000' ] || fail 'CPU limit'
printf '%s\n' 'PASS cgroup v2 records 512 MiB/no swap, 64 PIDs, 1 CPU (no pressure test)'
