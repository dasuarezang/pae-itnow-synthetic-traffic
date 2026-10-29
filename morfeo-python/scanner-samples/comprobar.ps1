# Lo mismo que comprobar.sh, en PowerShell (Windows).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$apps = "s1-mvc", "s2-iface", "s3-webflux", "s4-mvcfn", "s5-datarest", "s6-multi", "j1-jersey", "q1-quarkus", "m1-micronaut"
foreach ($d in $apps) {
    Write-Host "Compilando $d"
    Push-Location $d; mvn -q -B -DskipTests package; Pop-Location
}
New-Item -ItemType Directory -Force truth | Out-Null
function Save-Dump($name) {
    $input | Select-String '^DUMP' | Where-Object { $_ -notmatch '/error' } | ForEach-Object { $_.Line } |
        Set-Content -Encoding utf8 "truth\$name.txt"
}
$spring = "s1-mvc\target\s1-mvc-1.0.jar", "s2-iface\target\s2-iface-1.0.jar", "s3-webflux\target\s3-webflux-1.0.jar",
          "s4-mvcfn\target\s4-mvcfn-1.0.jar", "s5-datarest\target\s5-datarest-1.0.jar", "s6-multi\s6-app\target\s6-app-1.0.jar"
foreach ($j in $spring) {
    java -jar $j --dump=true --server.port=-1 --spring.main.banner-mode=off --logging.level.root=WARN |
        Save-Dump ([IO.Path]::GetFileNameWithoutExtension($j))
}
java -cp j1-jersey\target\j1-jersey-1.0.jar com.example.j1.Main | Save-Dump "j1-jersey-1.0"
python dump-openapi.py q1-quarkus\target\openapi\openapi.json | Save-Dump "q1-quarkus-1.0-runner"
java -jar m1-micronaut\target\m1-micronaut-1.0.jar --dump | Save-Dump "m1-micronaut-1.0"
python compare.py @spring "j1-jersey\target\j1-jersey-1.0.jar" "q1-quarkus\target\q1-quarkus-1.0-runner.jar" "m1-micronaut\target\m1-micronaut-1.0.jar"
