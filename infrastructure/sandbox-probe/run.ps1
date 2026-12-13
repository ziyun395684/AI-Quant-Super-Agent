# Synthetic POC-22 probe only. Never accepts arbitrary payloads or host mounts.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

$availableKiB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory
$stats = @(docker stats --no-stream --format '{{.Name}} {{.MemPerc}}' aqs-poc-mysql aqs-poc-redis)
if ($LASTEXITCODE -or $availableKiB -lt 2097152 -or $stats.Count -ne 2) {
    throw 'Sandbox probe blocked by host resource/daemon preflight.'
}
foreach ($stat in $stats) {
    if ($stat -notmatch '^aqs-poc-(mysql|redis) ([\d.]+)%$' -or [double]$Matches[2] -ge 75) {
        throw 'Sandbox probe blocked by project container memory preflight.'
    }
}
Write-Host "Host available KiB: $availableKiB; $($stats -join '; ')"

# Test-built image, no pull, no volumes. Keep probe containers (not running).
$image = 'aqs-poc-sandbox-probe:m02-20261212-r2'
$volumes = docker image inspect $image --format '{{json .Config.Volumes}}'
if ($LASTEXITCODE -or $volumes -ne 'null') {
    throw 'Project sandbox probe image unavailable or declares volumes.'
}

foreach ($size in @('64m', '8m')) {
    $name = 'aqs-poc-sandbox-probe-' + ([Guid]::NewGuid().ToString('N').Substring(0, 8))
    $id = docker create --pull never --name $name --label com.aqs.scope=synthetic-sandbox-probe `
        --network none --ipc none --read-only --cap-drop ALL `
        --security-opt no-new-privileges=true --user 10001:10001 `
        --memory 512m --memory-swap 512m --cpus 1 --pids-limit 64 `
        --tmpfs "/tmp:rw,noexec,nosuid,nodev,size=$size" $image
    if ($LASTEXITCODE) { throw "Could not create synthetic probe $name." }
    $shape = docker inspect $id --format '{{json .Mounts}} {{.HostConfig.NetworkMode}} {{.HostConfig.Privileged}} {{.HostConfig.ReadonlyRootfs}}'
    if ($LASTEXITCODE -or $shape -ne '[] none false true') {
        throw "Probe $name has unexpected settings; refusing to start it."
    }

    $output = @(docker start -a $id 2>&1)
    $code = $LASTEXITCODE
    Write-Host "Retained synthetic probe: $name; tmpfs=$size; workload exit=$code"
    $output | ForEach-Object { Write-Output "$_" }
    docker inspect $id --format '{{.State.Status}} docker-exit={{.State.ExitCode}} oom={{.State.OOMKilled}} image={{.Image}}'
    if ($LASTEXITCODE) { throw "Could not read synthetic probe state for $name." }
    if ($size -eq '64m') {
        if ($code -ne 0 -or ($output -join "`n") -notmatch 'PASS cgroup v2') {
            throw 'Baseline probe failed.'
        }
    } elseif ($code -ne 1 -or ($output -join "`n") -notmatch 'FAIL tmpfs flags or 64MiB limit missing') {
        throw 'Probe did not detect the altered tmpfs limit.'
    }
}
Write-Output 'PASS baseline isolation settings and a negative configuration-control run'
