<#
MORFEO with only Docker (Windows). Runs MORFEO inside the tools image (docker/), with this repository mounted and the
Docker of this machine, so nothing else has to be installed: no Python, kind, kubectl, Java or JMeter.

  .\morfeo.cmd morfeo <command>     the processing block:  .\morfeo.cmd morfeo generate --jar app.jar --logs trafico.json --out-dir build
  .\morfeo.cmd lab <command>        the lab:               .\morfeo.cmd lab up   /   .\morfeo.cmd lab run scenarios\plan.jmx
  .\morfeo.cmd load <folder>        load a bundle of morfeo-lab bundle (a machine without the internet)
  .\morfeo.cmd test                 the tests of both modules
  .\morfeo.cmd shell                a shell with kubectl, kind and docker

Paths: relative ones work as usual. Absolute ones must be inside this repository or the current folder (they are the
only folders the container sees); backslashes are turned into slashes.
#>
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Version = (Get-Content -Raw (Join-Path $Root "docker\VERSION")).Trim()
$Image = "morfeo/tools:$Version"
$Launcher = if ((Get-Location).Path.TrimEnd('\') -eq $Root.TrimEnd('\')) { ".\morfeo.cmd" } else { "& '$Root\morfeo.cmd'" }

function Fail($msg) { Write-Host "  x $msg" -ForegroundColor Red; exit 2 }

# Runs a check such as `docker image inspect` with no output and says whether it succeeded. Windows PowerShell 5.1
# (the one morfeo.cmd starts) turns what a native command writes to stderr into an error when the stream is
# redirected, and with "Stop" the script would end on the first "No such image" before looking at the exit code.
function Test-Native([scriptblock]$Command) {
    $ErrorActionPreference = "Continue"
    $global:LASTEXITCODE = $null   # a command that does not even start must not read the code of an earlier one
    & $Command *> $null
    return $LASTEXITCODE -eq 0
}

if ($args.Count -eq 0 -or $args[0] -in @("help", "-h", "--help")) {
    Get-Content (Join-Path $Root "morfeo.ps1") | Select-Object -Skip 1 -First 12
    exit 0
}

# ---------------------------------------------------------------- Docker
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fail "Docker is not installed (or 'docker' is not in the PATH): install Docker Desktop and open a new terminal."
}
if (-not (Test-Native { docker info --format "{{.ServerVersion}}" })) {
    Fail "Docker is not running. Open Docker Desktop, wait until it says 'Engine running' and try again."
}

# ---------------------------------------------------------------- load: images of a bundle, without the tools image
if ($args[0] -eq "load") {
    if ($args.Count -lt 2) { Fail "Which folder? $Launcher load <folder of morfeo-offline-...>" }
    $Dir = (Resolve-Path $args[1]).Path
    $Manifest = Join-Path $Dir "manifest.json"
    if (-not (Test-Path $Manifest)) { Fail "$Dir has no manifest.json: give the folder morfeo-offline-<arch> that bundle wrote" }
    $M = Get-Content -Raw $Manifest | ConvertFrom-Json
    $Arch = (docker info --format "{{.Architecture}}").Trim()
    $Mine = @{ "x86_64" = "amd64"; "amd64" = "amd64"; "aarch64" = "arm64"; "arm64" = "arm64" }[$Arch]
    if ($Mine -and $M.arch -ne $Mine) { Fail "This bundle is for $($M.arch) and this machine is ${Mine}: use the folder morfeo-offline-$Mine" }
    $i = 0
    foreach ($img in $M.images) {
        $i++
        Write-Host ("  [{0}/{1}] {2}  ({3})" -f $i, $M.images.Count, $img.what, $img.image)
        docker load -q -i (Join-Path $Dir $img.file) | Out-Null
        if ($LASTEXITCODE -ne 0) { Fail "docker load of $($img.file) failed" }
    }
    Write-Host "  OK $($M.images.Count) images loaded (commit $($M.commit)). Next: $Launcher lab up" -ForegroundColor Green
    exit 0
}

# ---------------------------------------------------------------- the tools image
if (-not (Test-Native { docker image inspect $Image })) {
    Write-Host "  The image $Image is not in Docker: building it (needs the internet, about 2 minutes)."
    Write-Host "  Without the internet, load a bundle first: $Launcher load <folder>"
    docker build -t $Image (Join-Path $Root "docker")
    if ($LASTEXITCODE -ne 0) { Fail "Could not build $Image" }
}

# the kind network: the container reaches the cluster by the names of its nodes (morfeo_lab/container.py)
if (-not (Test-Native { docker network inspect kind })) {
    # another launcher may create it at the same moment: only a network that is still missing is a failure
    if (-not (Test-Native { docker network create kind }) -and -not (Test-Native { docker network inspect kind })) {
        Fail "Could not create the Docker network 'kind'. Run 'docker network create kind' to see why."
    }
}

# ---------------------------------------------------------------- folders and paths
$Cwd = (Get-Location).Path
$Mounts = @("-v", "${Root}:/work")
$Rel = $null
if ($Cwd.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) {
    $Rel = $Cwd.Substring($Root.Length).TrimStart('\').Replace('\', '/')
    $WorkDir = if ($Rel) { "/work/$Rel" } else { "/work" }
} else {
    $Mounts += @("-v", "${Cwd}:/cwd")
    $WorkDir = "/cwd"
}

function ToContainer([string]$a) {
    foreach ($pair in @(@($Root, "/work"), @($Cwd, $WorkDir))) {
        $p = $pair[0].TrimEnd('\')
        $i = $a.IndexOf($p, [StringComparison]::OrdinalIgnoreCase)
        if ($i -ge 0) { $a = $a.Substring(0, $i) + $pair[1] + $a.Substring($i + $p.Length) }
    }
    if ($a -match '(^|[=\s])[A-Za-z]:\\') {
        Write-Host "  ! $a is outside the repository and the current folder: the container cannot see it" -ForegroundColor Yellow
    }
    return $a.Replace('\', '/')
}
$Rest = @($args | ForEach-Object { ToContainer "$_" })

# ---------------------------------------------------------------- what the command needs
$Ports = @()
$IsLabRun = ($Rest.Count -ge 2 -and $Rest[0] -in @("lab", "morfeo-lab") -and $Rest[1] -in @("run", "stress"))
if ($IsLabRun) {
    # the stop page of `run` (the Stop button of Grafana), on 127.0.0.1 of this machine only
    $Stop = 7071
    $LabYaml = Join-Path $Root "morfeo-lab\config\lab.yaml"
    if (Test-Path $LabYaml) {
        $m = Select-String -Path $LabYaml -Pattern '^\s*stop:\s*(\d+)' | Select-Object -First 1
        if ($m) { $Stop = $m.Matches[0].Groups[1].Value }
    }
    $Ports = @("-p", "127.0.0.1:${Stop}:${Stop}")
}
$Name = if ($IsLabRun) { "morfeo-" + $Rest[1] } else { $null }
# `lab resources` shows and sets the memory and CPUs of Docker (WSL 2) in %USERPROFILE%\.wslconfig: the container is
# Linux, so it is told the machine is Windows and gets that one file (an empty one is the same as none for WSL)
$HostOpts = @()
if ($Rest.Count -ge 2 -and $Rest[0] -in @("lab", "morfeo-lab") -and $Rest[1] -eq "resources") {
    $Wsl = Join-Path $env:USERPROFILE ".wslconfig"
    if (-not (Test-Path $Wsl)) { New-Item -ItemType File -Path $Wsl | Out-Null }
    $HostOpts = @("-v", "${Wsl}:/host/.wslconfig", "-e", "MORFEO_HOST_OS=windows", "-e", "MORFEO_WSLCONFIG=/host/.wslconfig",
              "-e", "MORFEO_HOST_CPUS=$([Environment]::ProcessorCount)")
}
$Off = [TimeZoneInfo]::Local.GetUtcOffset([DateTime]::Now)
$Tz = "LOCAL{0}{1:00}:{2:00}" -f $(if ($Off -lt [TimeSpan]::Zero) { "+" } else { "-" }), [Math]::Abs($Off.Hours), [Math]::Abs($Off.Minutes)
$Tty = if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { @("-i") } else { @("-it") }

$Run = @("run", "--rm") + $Tty + @("--network", "kind", "-v", "/var/run/docker.sock:/var/run/docker.sock") + $Mounts +
       @("-w", $WorkDir, "-e", "MORFEO_CMD=$Launcher lab", "-e", "TZ=$Tz") +
       $(if ($env:NO_COLOR) { @("-e", "NO_COLOR=1") } else { @() }) + $Ports + $HostOpts +
       $(if ($Name) { @("--name", $Name) } else { @() }) + @($Image) + $Rest
& docker @Run
exit $LASTEXITCODE
