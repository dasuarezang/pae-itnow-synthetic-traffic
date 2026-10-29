#!/usr/bin/env bash
# Compila las nueve aplicaciones, saca de cada framework la lista real de rutas y la compara con `morfeo scan`.
# Necesita JDK 21, Maven y morfeo instalado (pip install -e .. desde morfeo-python).
set -euo pipefail
cd "$(dirname "$0")"
apps=(s1-mvc s2-iface s3-webflux s4-mvcfn s5-datarest s6-multi j1-jersey q1-quarkus m1-micronaut)
for d in "${apps[@]}"; do
  echo "Compilando $d"
  (cd "$d" && mvn -q -B -DskipTests package)
done
mkdir -p truth
dump() { grep '^DUMP' | grep -v '/error' > "truth/$1.txt"; }
# Spring Boot: MappingDump imprime las rutas registradas; --server.port=-1 no abre ningún puerto
for j in s1-mvc/target/s1-mvc-1.0.jar s2-iface/target/s2-iface-1.0.jar s3-webflux/target/s3-webflux-1.0.jar \
         s4-mvcfn/target/s4-mvcfn-1.0.jar s5-datarest/target/s5-datarest-1.0.jar s6-multi/s6-app/target/s6-app-1.0.jar; do
  java -jar "$j" --dump=true --server.port=-1 --spring.main.banner-mode=off --logging.level.root=WARN | dump "$(basename "$j" .jar)"
done
java -cp j1-jersey/target/j1-jersey-1.0.jar com.example.j1.Main | dump j1-jersey-1.0          # modelo de recursos de Jersey
python dump-openapi.py q1-quarkus/target/openapi/openapi.json | dump q1-quarkus-1.0-runner    # OpenAPI de Quarkus
java -jar m1-micronaut/target/m1-micronaut-1.0.jar --dump | dump m1-micronaut-1.0             # router de Micronaut
python compare.py s1-mvc/target/s1-mvc-1.0.jar s2-iface/target/s2-iface-1.0.jar s3-webflux/target/s3-webflux-1.0.jar \
  s4-mvcfn/target/s4-mvcfn-1.0.jar s5-datarest/target/s5-datarest-1.0.jar s6-multi/s6-app/target/s6-app-1.0.jar \
  j1-jersey/target/j1-jersey-1.0.jar q1-quarkus/target/q1-quarkus-1.0-runner.jar m1-micronaut/target/m1-micronaut-1.0.jar
