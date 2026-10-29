# Lo mismo que comprobar.sh, en PowerShell (Windows).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
foreach ($d in "s1-mvc", "s2-iface", "s3-webflux", "s4-mvcfn", "s5-datarest", "s6-multi") {
    Write-Host "Compilando $d"
    Push-Location $d; mvn -q -B -DskipTests package; Pop-Location
}
$jars = "s1-mvc\target\s1-mvc-1.0.jar", "s2-iface\target\s2-iface-1.0.jar", "s3-webflux\target\s3-webflux-1.0.jar",
        "s4-mvcfn\target\s4-mvcfn-1.0.jar", "s5-datarest\target\s5-datarest-1.0.jar", "s6-multi\s6-app\target\s6-app-1.0.jar"
New-Item -ItemType Directory -Force truth | Out-Null
foreach ($j in $jars) {
    $name = [IO.Path]::GetFileNameWithoutExtension($j)
    java -jar $j --dump=true --server.port=-1 --spring.main.banner-mode=off --logging.level.root=WARN |
        Select-String '^DUMP' | Where-Object { $_ -notmatch '/error' } | ForEach-Object { $_.Line } |
        Set-Content -Encoding utf8 "truth\$name.txt"
}
python compare.py @jars
