#!/usr/bin/env bash
# Compila las seis aplicaciones, saca de Spring la lista real de rutas y la compara con `morfeo scan`.
# Necesita JDK 21, Maven y morfeo instalado (pip install -e .. desde morfeo-python).
set -euo pipefail
cd "$(dirname "$0")"
for d in s1-mvc s2-iface s3-webflux s4-mvcfn s5-datarest s6-multi; do
  echo "Compilando $d"
  (cd "$d" && mvn -q -B -DskipTests package)
done
jars=(s1-mvc/target/s1-mvc-1.0.jar s2-iface/target/s2-iface-1.0.jar s3-webflux/target/s3-webflux-1.0.jar
      s4-mvcfn/target/s4-mvcfn-1.0.jar s5-datarest/target/s5-datarest-1.0.jar s6-multi/s6-app/target/s6-app-1.0.jar)
mkdir -p truth
for j in "${jars[@]}"; do
  # --server.port=-1: Spring crea las rutas pero no abre ningún puerto (WebFlux sale antes de arrancar Netty)
  java -jar "$j" --dump=true --server.port=-1 --spring.main.banner-mode=off --logging.level.root=WARN \
    | grep '^DUMP' | grep -v '/error' > "truth/$(basename "$j" .jar).txt"
done
python compare.py "${jars[@]}"
