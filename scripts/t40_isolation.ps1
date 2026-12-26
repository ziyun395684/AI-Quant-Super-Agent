param([string]$Run)
$ErrorActionPreference='Stop'
if ($Run -notmatch '^live[0-9]{2}$') {throw 'unique run name required'}
$root = (Get-Location).Path
$base=Join-Path $root 'artifacts/v33/T40/worker-261226-0840'
if((Split-Path $PSScriptRoot -Parent) -ne $root){throw 'project scripts only'}
for($p=$base;$p -ne $root;$p=Split-Path $p -Parent){
    if((Get-Item -LiteralPath $p).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'redirected base'}
}
$dir = Join-Path $base $Run
if (Test-Path -LiteralPath $dir){throw 'new output required'}
$img = 'sha256:a43152ed362ebab06cd57c8baf665b11c430a28b9b22b53c6ba78ebf9d8ad3e1'
$python = 'C:/Users/hbq/.conda/envs/p311/python.exe'
if ($env:LAB_OFFLINE -ne '1' -or $env:AQS_PROFILE -ne 'LAB_OFFLINE' -or $env:AQS_V33_LAB_HOST){throw 'LAB only'}
if ((git rev-parse --show-toplevel) -ne $root.Replace('\','/')) {throw 'wrong cwd'}
New-Item -ItemType Directory -Path $dir | Out-Null
function Write-T40Record([string]$op, $result) {
    [ordered]@{utc=[DateTime]::UtcNow.ToString("o");op=$op;result=$result}|ConvertTo-Json -Depth 7 -Compress|Add-Content -LiteralPath "$dir/events.jsonl" -Encoding utf8
}
function Invoke-T40Host ([string]$operation, [string]$kind) {
    $argv=@('-B','-I','scripts/t40_isolation.py',$operation,$Run)
    if($kind){$argv+=$kind}
    Write-T40Record 'host' $argv
    $out=& $python @argv
    Write-T40Record 'host-exit' $LASTEXITCODE
    if($LASTEXITCODE){throw 'offline fixture failed'}
    Write-T40Record 'host-status' $out
}
function Invoke-T40Docker {
    $result=& docker --context desktop-linux @args
    if ($LASTEXITCODE){throw "docker $($args[0]) exited $LASTEXITCODE"}
    return $result
}
function Test-T40Windows {
    $free=& $python -I -S -B -c 'import ctypes; x=(ctypes.c_uint64*8)(); x[0]=64; assert ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(x)); print(x[2]//1024)'
    if ($LASTEXITCODE -or $free -notmatch '^\d+$'){throw 'host measurement failed'}
    Write-T40Record windows_KiB $free
    return ([long]$free -ge 2097152)
}
function Wait-T40Capacity {
    if ($script:waited -ge 480) {throw 'capacity not available'}
    $script:waited+=5
    Start-Sleep -Seconds 5
}
function Test-T40Floor {
    while (!(Test-T40Windows)){ Wait-T40Capacity }
}
function Test-T40Local {
    Test-T40Floor
    if ($env:DOCKER_HOST -or ($env:DOCKER_CONTEXT -and $env:DOCKER_CONTEXT -ne 'desktop-linux')) {throw 'context override'}
    $current=& docker context show
    if ($LASTEXITCODE -or $current -ne 'desktop-linux'){throw 'wrong context'}
    $endpoint=Invoke-T40Docker context inspect desktop-linux --format '{{.Endpoints.docker.Host}}'
    if ($endpoint -ne 'npipe:////./pipe/dockerDesktopLinuxEngine'){throw 'local named pipe required'}
    Write-T40Record context @($current,$endpoint)
    $running=((& wsl.exe --list --running --quiet) -replace "\x00","")
    if ($LASTEXITCODE -or $running -notcontains 'docker-desktop'){throw 'desktop must already be running'}
    $line=(& wsl.exe -d docker-desktop --exec cat /proc/meminfo 2>$null) | Select-String '^MemAvailable:\s+(\d+) kB'
    if ($LASTEXITCODE -or !$line){throw 'WSL measurement failed'}
    $mem=$line.Matches.Groups[1].Value
    Write-T40Record wsl_KiB $mem
    if ([long]$mem -lt 2097152){throw 'WSL capacity'}
}
function Test-T40Load {
    if ($script:pause){throw '75 percent guard active'}
    $rows=@(Invoke-T40Docker ps --filter 'name=^/aqs-' --format '{{.Names}}')
    Write-T40Record project_count $rows.Count
    if($rows.Count){
        if(@($rows | Where-Object {$_ -notmatch '^aqs-[\w.-]+$'}).Count){throw 'unowned row'}
        $stats=@(Invoke-T40Docker stats --no-stream --format '{{.Name}} {{.MemPerc}}' @rows)
        if($stats.Count -ne $rows.Count){throw 'incomplete load'}
        foreach($line in $stats){
            if($line -notmatch '^(aqs-[\w.-]+) (\d+(?:\.\d+)?)%$' -or $Matches[1] -notin $rows){throw 'bad project measurement'}
            Write-T40Record project_load $line
            if([double]$Matches[2] -ge 75){throw 'project busy'}
        }
    }
}
function Test-T40Inventory {
    Test-T40Local
    Write-T40Record engine (Invoke-T40Docker version --format '{{.Client.Version}} {{.Server.Version}} {{.Server.Os}} {{.Server.Arch}}')
    Write-T40Record compose (Invoke-T40Docker compose version --short)
    Write-T40Record capacity (Invoke-T40Docker info --format '{{.MemTotal}} {{.NCPU}}')
    Write-T40Record listeners_count ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Count)
    Write-T40Record project (Invoke-T40Docker ps -a --filter 'name=^/aqs-poc-' --format '{{.Names}} {{.Image}} {{.State}} {{.Ports}}')
    Write-T40Record networks (Invoke-T40Docker network ls --filter 'name=aqs-poc' --format '{{.Name}}')
    Write-T40Record volumes (Invoke-T40Docker volume ls --filter 'name=aqs-poc' --format '{{.Name}}')
    Test-T40Load
    $local=@(Invoke-T40Docker image ls --filter 'reference=aqs-poc-blind-worker*' --no-trunc --format '{{.ID}}')
    if ($local -notcontains $img){throw 'project image unavailable'}
    $image=Invoke-T40Docker image inspect $img --format '{{.Id}} {{.Os}} {{.Architecture}} {{.Size}} {{.Config.User}}'
    Write-T40Record image $image
    if ($image -ne "$img linux amd64 126593812 10001:10001"){throw 'unexpected local image'}
}
function Invoke-T40One([string]$case) {
    Write-T40Record case $case
    Test-T40Local
    Test-T40Load
    $isResearch=$case -in @('research','review')
    if(!$isResearch){Invoke-T40Host reserve $case}
    $identity=if ($isResearch){'10002:10002'}else{'10001:10001'}
    $name="aqs-poc-t40-$Run-$case"
    $binds=@{'/t40'=@('runtime',$false)}
    $entry=@($case)
    if($isResearch){
        $binds['/research']=@('research',$true)
        $script='/t40/scripts/t40_isolation_research.py'
        if($case -eq 'review'){$binds['/disclosures']=@('disclosures',$false)}
    }else{
        $script='/audit/scripts/t40_isolation_worker.py'
        $binds['/audit']=@('auditor',$false)
        $binds['/aqs-input']=@("$case/input",$false)
        $binds['/aqs-output']=@("$case/output",$true)
        if($case -ne 'cross'){$binds['/aqs-blind']=@("$case/blind",$false)}
    }
    $opts=@('create','--name',$name,'--label',"aqs.t40=$Run",'--pull=never','--user',$identity,'--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--memory','256m','--memory-swap','256m','--pids-limit','48','--cpus','0.50','--log-driver','local','--log-opt','max-size=1m','--log-opt','max-file=1','--log-opt','compress=false','--restart','no','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=8388608','--workdir','/t40','--env','LAB_OFFLINE=1','--env','AQS_PROFILE=LAB_OFFLINE','--entrypoint','python3')
    foreach ($dest in $binds.Keys){
        $src=(Resolve-Path -LiteralPath (Join-Path $dir $binds[$dest][0])).Path
        if(((Get-Item -LiteralPath $src).Attributes -band [IO.FileAttributes]::ReparsePoint) -or !$src.StartsWith("$dir\")){throw 'mount outside run'}
        $flag=if($binds[$dest][1]){''}else{',readonly'}
        $opts+=@('--mount',"type=bind,src=$src,dst=$dest$flag")
    }
    $opts+=@($img,'-I','-B','-S',$script)+$entry
    Test-T40Floor
    Write-T40Record create $opts
    $id=Invoke-T40Docker @opts
    if($id -notmatch '^[a-f0-9]{64}$'){throw 'unregistered container'}
    Write-T40Record id $id
    try{
        $format='{{.Image}} {{.Config.User}} {{.HostConfig.NetworkMode}} {{.HostConfig.ReadonlyRootfs}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}} {{.HostConfig.NanoCpus}} {{.HostConfig.PidsLimit}} {{.HostConfig.Privileged}} {{.HostConfig.RestartPolicy.Name}} {{index .Config.Labels "aqs.t40"}}'
        $facts=Invoke-T40Docker inspect --format $format $id
        Write-T40Record limits $facts
        if($facts -ne "$img $identity none true 268435456 268435456 500000000 48 false no $Run"){throw 'container contract'}
        $actual=Invoke-T40Docker inspect --format '{{json .Mounts}}' $id | ConvertFrom-Json
        if(@($actual).Count -ne $binds.Count){throw 'mount count'}
        foreach($m in $actual){
            $pair=$binds[$m.Destination]
            if(!$pair -or $m.Type -ne 'bind' -or $m.RW -ne $pair[1]){throw 'wrong mount'}
            $want=(Resolve-Path -LiteralPath (Join-Path $dir $pair[0])).Path.Replace('\','/')
            $linux=$want[0].ToString().ToLower()+$want.Substring(2)
            if($m.Source.Replace('\','/') -notin @($want,"/run/desktop/mnt/host/$linux","/host_mnt/$linux")){throw 'unapproved mount source'}
            Write-T40Record mount @($pair[0],$m.Destination,$m.RW)
        }
        if(Invoke-T40Docker port $id){throw 'unexpected port'}
        $security=Invoke-T40Docker inspect --format '{{json .HostConfig.CapDrop}} {{json .HostConfig.SecurityOpt}} {{.HostConfig.LogConfig.Type}} {{.HostConfig.PublishAllPorts}}' $id
        Write-T40Record isolation $security
        if($security -notmatch '^\["(CAP_)?ALL"\] \["no-new-privileges(:true)?"\] local false$'){throw 'unexpected isolation policy'}
        do {
            Test-T40Local
            Test-T40Load
            $ready=Test-T40Windows
            if(!$ready){Wait-T40Capacity}
        } while(!$ready)
        $started=Invoke-T40Docker start $id
        if($started -ne $id){throw 'wrong start'}
        Write-T40Record started $id
        $until=(Get-Date).AddSeconds(120)
        do{
            $state=Invoke-T40Docker inspect --format '{{.State.Status}}' $id
            if($state -eq 'exited'){break}
            if((Get-Date) -gt $until){throw 'runtime deadline'}
            $usage=Invoke-T40Docker stats --no-stream --format '{{.MemPerc}}' $id
            Write-T40Record memory $usage
            if($usage -match '^(\d+(?:\.\d+)?)%$'){
                if([double]$Matches[1] -ge 85){throw '85 percent resource stop'}
                if([double]$Matches[1] -ge 75){$script:pause=$true}
            }elseif((Invoke-T40Docker inspect --format '{{.State.Status}}' $id) -ne 'exited'){throw 'missing runtime load'}
            Start-Sleep -Milliseconds 200
        }while($true)
        $exit=Invoke-T40Docker inspect --format '{{.State.ExitCode}} {{.State.OOMKilled}} {{.RestartCount}}' $id
        Write-T40Record exit $exit
        $wanted=if($case -eq 'interrupted'){'74 false 0'}else{'0 false 0'}
        $logs=& docker --context desktop-linux logs $id 2>&1
        $logStatus=$LASTEXITCODE
        Write-T40Record loglines @($logs).Count
        if($logStatus -or $logs -or $exit -ne $wanted){
            foreach($line in $logs){
                if("$line" -match 'File "[^"]*/([a-zA-Z0-9_]+\.py)", line (\d+)'){
                    Write-T40Record error_location @($Matches[1],$Matches[2])
                }elseif("$line" -match '^([A-Za-z]+Error):'){
                    Write-T40Record error_type $Matches[1]
                }
            }
            throw 'unexpected output or exit'
        }
    }finally{
        $owner=Invoke-T40Docker inspect --format '{{.Id}} {{.Name}} {{index .Config.Labels "aqs.t40"}}' $id
        if($owner -ne "$id /$name $Run"){throw 'ownership mismatch'}
        $null=Invoke-T40Docker rm --force $id
        if(Invoke-T40Docker ps -a --filter "id=$id" --format '{{.ID}}'){throw 'cleanup failed'}
        Write-T40Record removed $id
    }
    if(!$isResearch){Invoke-T40Host reconcile $case}
}
$script:waited=0
$script:pause=$false
Test-T40Inventory
Invoke-T40Host stage
foreach($case in 'research','normal','cross','interrupted','review'){Invoke-T40One $case}
Invoke-T40Host inspect
Write-T40Record done 'synthetic only'
Write-Output "T40 $Run finished"
