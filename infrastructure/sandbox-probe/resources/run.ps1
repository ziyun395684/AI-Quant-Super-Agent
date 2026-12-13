# POC-22 SEC-06–09. Only runs the five fixed fixtures from this directory.
# Requires PowerShell 7, Docker Desktop Linux containers and the locally built probe image.
# No volume, host mount, network, arbitrary command or image parameters.
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:docker = (Get-Command docker -CommandType Application | Select-Object -First 1).Source

function Invoke-ProbeDocker {
    param([string[]]$Arguments, [int]$TimeoutMs = 5000, [switch]$AllowTimeout)
    $psi = [Diagnostics.ProcessStartInfo]::new($script:docker)
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($arg in (@('--context', 'desktop-linux') + $Arguments)) { $psi.ArgumentList.Add($arg) }
    $process = [Diagnostics.Process]::Start($psi)
    try {
        $output = $process.StandardOutput.ReadToEndAsync()
        $errors = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutMs)) {
            try { $process.Kill() } catch { if (-not $process.HasExited) { throw } }
            if (-not $process.WaitForExit(2000)) { throw 'Docker CLI still running after termination.' }
            if (-not $AllowTimeout) { throw "Docker $($Arguments[0]) CLI timed out." }
            return
        }
        if ($process.ExitCode -ne 0) {
            $message = $errors.GetAwaiter().GetResult().Trim()
            throw "Docker $($Arguments[0]) CLI exit=$($process.ExitCode): $message"
        }
        return $output.GetAwaiter().GetResult().Trim()
    } finally {
        $process.Dispose()
    }
}

function Assert-ProbeResources {
    $available = (Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 5).FreePhysicalMemory
    if ($available -lt 2097152) { throw "BLOCKED: host free KiB=$available; need >=2097152 before starting a case." }
    $stats = Invoke-ProbeDocker -Arguments @('stats', '--no-stream', '--format', '{{.Name}} {{.MemPerc}}', 'aqs-poc-mysql', 'aqs-poc-redis')
    $lines = @($stats -split '\r?\n')
    if ($lines.Count -ne 2) { throw 'BLOCKED: need both project resource metrics.' }
    $seen = @{}
    foreach ($line in $lines) {
        if ($line -notmatch '^(aqs-poc-(mysql|redis)) ([0-9.]+)%$' -or [double]$Matches[3] -ge 75 -or $seen.ContainsKey($Matches[1])) {
            throw 'BLOCKED: invalid project resource metrics or project container memory >=75%.'
        }
        $seen[$Matches[1]] = $true
    }
    Write-Output "Preflight: host free KiB=$available; $($lines -join '; ')"
}

function Test-ProbeCase {
    param([string]$Case, [string]$Image)
    Assert-ProbeResources
    $memory = if ($Case -eq 'memory') { 32MB } else { 64MB }
    $cpus = if ($Case -eq 'cpu') { '0.10' } else { '0.25' }
    $nanoCpus = if ($Case -eq 'cpu') { 100000000 } else { 250000000 }
    $pids = if ($Case -eq 'pids') { 6 } else { 16 }
    $name = "aqs-poc-sandbox-rsrc-$Case-" + [Guid]::NewGuid().ToString('N').Substring(0, 12)
    $id = Invoke-ProbeDocker -Arguments @(
        'create', '--pull', 'never', '--name', $name, '--label', 'com.aqs.scope=synthetic-sandbox-resource-probe',
        '--network', 'none', '--ipc', 'none', '--cgroupns', 'private', '--read-only', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges=true', '--user', '10001:10001', '--no-healthcheck',
        '--memory', "$memory", '--memory-swap', "$memory", '--cpus', $cpus, '--pids-limit', "$pids",
        '--log-driver', 'local', '--log-opt', 'max-size=1m', '--log-opt', 'max-file=1', '--log-opt', 'compress=false', $Image, $Case
    )
    if ($id -cnotmatch '^[a-f0-9]{64}$') { throw "Invalid container ID for $name." }
    Write-Output "Retained fixture: $name id=$id image=$Image"
    $template = '{{.Image}} {{.State.Status}} {{.Config.User}} {{.HostConfig.NetworkMode}} {{.HostConfig.IpcMode}} {{.HostConfig.CgroupnsMode}} {{.HostConfig.Privileged}} {{.HostConfig.ReadonlyRootfs}} {{json .HostConfig.CapDrop}} {{json .HostConfig.SecurityOpt}} {{json .Mounts}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}} {{.HostConfig.NanoCpus}} {{.HostConfig.PidsLimit}} {{.HostConfig.LogConfig.Type}}'
    $shape = Invoke-ProbeDocker -Arguments @('inspect', '--format', $template, $id)
    $expected = "$Image created 10001:10001 none none private false true " + '["ALL"] ["no-new-privileges=true"] []' + " $memory $memory $nanoCpus $pids local"
    if ($shape -cne $expected) { throw "Unexpected isolation for ${name}: $shape" }
    Write-Output "Verified pre-start isolation: $shape"

    $mayBeRunning = $false
    try {
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $mayBeRunning = $true
        $null = Invoke-ProbeDocker -Arguments @('start', $id)
        $controllerCase = $Case -in @('timeout', 'control')
        $deadlineMs = if ($controllerCase) { 2000 } else { 8000 }
        $remaining = [int][Math]::Max(0, $deadlineMs - $clock.ElapsedMilliseconds)
        $exit = if ($remaining -gt 0) { Invoke-ProbeDocker -Arguments @('wait', $id) -TimeoutMs $remaining -AllowTimeout }
        $action = 'none'
        if ($null -eq $exit) {
            if ($Case -ne 'timeout') { throw "Unexpected deadline in $Case." }
            $live = Invoke-ProbeDocker -Arguments @('inspect', '--format', '{{.State.Status}}', $id)
            $started = Invoke-ProbeDocker -Arguments @('logs', $id)
            if ($live -cne 'running' -or $started -cne 'timeout workload started') {
                throw "Timeout fixture lacks a running state or the expected start marker."
            }
            $actionAt = $clock.ElapsedMilliseconds
            if ($actionAt -lt $deadlineMs -or $actionAt -ge 5000) { throw "Timeout kill outside tolerance: ${actionAt}ms." }
            $killed = Invoke-ProbeDocker -Arguments @('kill', '--signal', 'KILL', $id) -TimeoutMs 3000
            if ($killed -cne $id) { throw 'Unexpected Docker kill target response.' }
            $action = 'host-sigkill'
            Write-Output "Host SIGKILL issued at ${actionAt}ms (deadline ${deadlineMs}ms)."
            $exit = Invoke-ProbeDocker -Arguments @('wait', $id) -TimeoutMs 3000
        }
        $elapsed = $clock.ElapsedMilliseconds
        $state = Invoke-ProbeDocker -Arguments @('inspect', '--format', '{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}} {{json .State.Error}}', $id)
        $logs = Invoke-ProbeDocker -Arguments @('logs', $id)
        Write-Output "Result: case=$Case wait_exit=$exit state=$state action=$action elapsed_ms=$elapsed"
        Write-Output "Workload stdout: $logs"
        $expectedCode = if ($Case -in @('memory', 'timeout')) { '137' } else { '0' }
        $expectedOom = if ($Case -eq 'memory') { 'true' } else { 'false' }
        if ($state.StartsWith('exited ')) { $mayBeRunning = $false }
        if ($exit -cne $expectedCode -or $state -cne ('exited ' + $expectedCode + ' ' + $expectedOom + ' ""')) {
            throw "Unexpected exit or Docker reason for $Case."
        }
        $valid = switch ($Case) {
            cpu { $action -ceq 'none' -and $logs -cmatch '^cpu nr_throttled_before=\d+ after=\d+ delta=[1-9]\d*$' }
            memory { $action -ceq 'none' -and $logs -ceq 'memory armed: 32MiB without swap, up to 64 MiB payload' }
            pids { $action -ceq 'none' -and $logs -cmatch '^pids max_before=\d+ after=\d+ delta=[1-9]\d* spawn_status=-?[1-9]\d*$' }
            timeout { $action -ceq 'host-sigkill' -and $logs -ceq 'timeout workload started' -and $elapsed -lt 6000 }
            control { $action -ceq 'none' -and $logs -ceq 'control workload completed' -and $elapsed -lt $deadlineMs }
        }
        if (-not $valid) { throw "Missing or contradictory acceptance evidence for $Case." }
        Write-Output "PASS $Case"
    } finally {
        if ($mayBeRunning) {
            try {
                $live = Invoke-ProbeDocker -Arguments @('inspect', '--format', '{{.State.Status}}', $id)
                if ($live -eq 'running') { $null = Invoke-ProbeDocker -Arguments @('kill', '--signal', 'KILL', $id) }
            } catch {
                Write-Warning "Could not confirm fixture cleanup for $id; check its runtime state. $($_.Exception.Message)"
            }
        }
    }
}

$mutex = [Threading.Mutex]::new($false, 'AQS-B2-SyntheticSandboxResourceProbe')
$held = $false
try {
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (-not $held) { throw 'Another sandbox resource matrix is running.' }
    $engine = Invoke-ProbeDocker -Arguments @('info', '--format', '{{.OSType}} {{.Architecture}} {{.CgroupVersion}}')
    if ($engine -cne 'linux x86_64 2') { throw "BLOCKED: expected Linux x86_64 cgroup v2, got $engine." }
    $version = Invoke-ProbeDocker -Arguments @('version', '--format', '{{.Client.Version}} {{.Server.Version}}')
    Write-Output "Engine: desktop-linux $engine; Client/Server $version; PowerShell $($PSVersionTable.PSVersion)"
    $tag = 'aqs-poc-sandbox-resource-probe:m02-20261212-r1'
    $meta = Invoke-ProbeDocker -Arguments @('image', 'inspect', $tag, '--format', '{{.Id}} {{json (index .Config "Volumes")}} {{json .Config.Entrypoint}}')
    if ($meta -cnotmatch '^(sha256:[a-f0-9]{64}) null \["/bin/sh","/aqs-pressure"\]$') {
        throw 'Expected locally built no-volume synthetic pressure image.'
    }
    $imageId = $Matches[1]
    foreach ($case in @('cpu', 'memory', 'pids', 'control', 'timeout')) { Test-ProbeCase -Case $case -Image $imageId }
    Write-Output 'PASS all five synthetic cases (SEC-06–09 resource mechanisms only)'
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
