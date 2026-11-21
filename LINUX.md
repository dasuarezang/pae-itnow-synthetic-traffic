# MORFEO en Linux

Guía paso a paso para usar MORFEO en Linux, sin Windows por medio: en un servidor o PC con Linux, o en la terminal de
Ubuntu dentro de WSL. Es la versión Linux de dos guías de Windows:

- el tutorial del [tutorial de Windows](docs/TUTORIAL-WINDOWS.md), que compila, pasa
  los tests y ejecuta un plan con JMeter contra la API;
- [morfeo-lab/TUTORIAL.md](morfeo-lab/TUTORIAL.md), que monta el lab en Kubernetes y lanza la demo de 10 minutos.

**El código es el mismo en Windows y en Linux.** Solo cambian la instalación de las herramientas y la forma de
escribir los comandos. Todos los comandos de esta guía son de **bash**.

> **Para usar MORFEO basta con Docker.** Con el lanzador `./morfeo` de la raíz (sección "MORFEO con solo Docker" del
> [README](README.md#morfeo-con-solo-docker-cualquier-pc-sin-instalar-nada-más)) no hace falta nada de los pasos 1.1,
> 1.3 y 1.4: Python, kind y kubectl van dentro de una imagen, y `./morfeo lab bundle` prepara una carpeta para un
> Linux sin internet. Esta guía sigue valiendo para desarrollar MORFEO o para instalarlo sin contenedores.

## 0. Dos formas de tener Linux

| | A. Ubuntu dentro de WSL (en un PC con Windows) | B. Linux de verdad (servidor, PC o máquina virtual) |
|---|---|---|
| Terminal | "Ubuntu" en el menú Inicio, no PowerShell | La del sistema |
| Docker | Docker Desktop de Windows, con la integración de WSL activada | Docker Engine instalado en Linux |
| Para qué | Probar en Linux desde el PC de siempre | Lo que tendrá ITnow en sus servidores |

Para MORFEO las dos son iguales: solo habla con `docker`, `kind` y `kubectl`. Lo único que no vale es escribir los
comandos en PowerShell.

Probado con Ubuntu 24.04 LTS. En otra distribución cambian los nombres de los paquetes del paso 1.1.

## 1. Instalar las herramientas

### 1.1. Git, JDK 21, Maven, Python y herramientas básicas

```bash
sudo apt update
sudo apt install -y git curl unzip openjdk-21-jdk maven python3 python3-venv python3-pip
```

Comprobad:

```bash
java -version      # 21.x
mvn -v             # Apache Maven 3.8 o superior, con "Java version: 21"
python3 --version  # 3.11 o superior
```

### 1.2. Docker

**Forma A, Ubuntu en WSL.** En PowerShell (una sola vez), instalad Ubuntu:

```powershell
wsl --install -d Ubuntu-24.04
```

Al acabar se abre la terminal de Ubuntu y pide un usuario y una contraseña de Linux. Después, en Docker Desktop:
Settings, Resources, WSL integration, activad **Ubuntu-24.04** y pulsad Apply & restart. Desde ese momento `docker`
funciona dentro de la terminal de Ubuntu con el motor de Docker Desktop. No instaléis otro Docker dentro de Ubuntu.

El límite de memoria sigue siendo el de `C:\Users\<usuario>\.wslconfig` (paso 1.2 de
[morfeo-lab/TUTORIAL.md](morfeo-lab/TUTORIAL.md)): con el lab en marcha, al menos 8 GB.

**Forma B, Linux de verdad.** Docker Engine y Compose desde los paquetes de Ubuntu:

```bash
sudo apt install -y docker.io docker-compose-v2
sudo usermod -aG docker "$USER"     # usar docker sin sudo
```

Cerrad la sesión y volved a entrar para que valga el grupo `docker`. Si Docker no arranca solo:
`sudo systemctl enable --now docker`.

**En las dos formas**, comprobad:

```bash
docker run --rm hello-world      # "Hello from Docker!"
docker compose version           # Docker Compose version v2...
```

### 1.3. kind y kubectl (solo para el lab)

Se descargan las versiones fijadas del proyecto y se comprueba su suma SHA-256:

```bash
mkdir -p ~/.local/bin && cd ~/.local/bin

curl -fsSLo kind https://github.com/kubernetes-sigs/kind/releases/download/v0.27.0/kind-linux-amd64
curl -fsSL https://github.com/kubernetes-sigs/kind/releases/download/v0.27.0/kind-linux-amd64.sha256sum \
  | sed 's/kind-linux-amd64/kind/' | sha256sum -c -

curl -fsSLo kubectl https://dl.k8s.io/release/v1.31.2/bin/linux/amd64/kubectl
echo "$(curl -fsSL https://dl.k8s.io/release/v1.31.2/bin/linux/amd64/kubectl.sha256)  kubectl" | sha256sum -c -

chmod +x kind kubectl
cd -
```

Las dos líneas `sha256sum` deben decir `OK`. En Ubuntu `~/.local/bin` ya está en el `PATH` si existía al iniciar
sesión; si `kind version` no responde, cerrad y abrid la terminal.

### 1.4. JMeter (solo para el tutorial de comprobación)

El lab trae su propio JMeter dentro de un contenedor. Para ejecutar un plan a mano contra la API:

```bash
mkdir -p ~/tools && cd ~/tools
curl -fsSLO https://archive.apache.org/dist/jmeter/binaries/apache-jmeter-5.6.3.tgz
curl -fsSLO https://archive.apache.org/dist/jmeter/binaries/apache-jmeter-5.6.3.tgz.sha512
sha512sum -c apache-jmeter-5.6.3.tgz.sha512 && tar xzf apache-jmeter-5.6.3.tgz
cd -
```

## 2. Descargar el código

```bash
cd ~
git clone https://github.com/dasuarezang/pae-itnow-synthetic-traffic.git
cd pae-itnow-synthetic-traffic
repo="$PWD"
```

En WSL, clonad dentro de Ubuntu (`~`) y no en `/mnt/c/...`: el disco de Windows es mucho más lento desde Linux y
puede cambiar los finales de línea de los scripts.

`$repo` se usa en los pasos siguientes. Las variables de la terminal se pierden al cerrarla: si abrís otra, repetid
`cd ~/pae-itnow-synthetic-traffic && repo="$PWD"`.

## 3. Comprobación de extremo a extremo (sin Kubernetes)

Lo mismo que los pasos 4 a 11 del [tutorial de Windows](docs/TUTORIAL-WINDOWS.md).

### 3.1. Tests y compilación de los módulos Java

```bash
cd "$repo/backend-java"
mvn clean package            # Tests run: 23, Failures: 0, Errors: 0 y target/bank-api-stress.jar
cd "$repo/simulador-usuarios"
mvn clean package            # Tests run: 12, Failures: 0, Errors: 0
```

Los tests del backend levantan PostgreSQL con Docker. La primera vez descargan la imagen `postgres:16`; con una red
lenta pueden pasar los 2 minutos de espera de Testcontainers y fallar. En ese caso, `docker pull postgres:16` y
repetid `mvn clean package`.

### 3.2. Tests del bloque Python

```bash
cd "$repo/morfeo-python"
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q -rs
```

Deben pasar todos menos unos pocos `skipped`, cada uno con su motivo (por ejemplo, los de JMeter si no está
definido `JMETER_HOME`, o el test obsoleto de `morfeo-parser.json`). Para que se ejecuten también los de JMeter:
`export JMETER_HOME=~/tools/apache-jmeter-5.6.3` antes de `pytest`.

### 3.3. La API y su base de datos

```bash
cd "$repo/backend-java"
docker compose up -d --build
curl -s localhost:7070/actuator/health          # {"status":"UP",...}
docker compose exec -T postgres psql -U banco -d banco < db/reset.sql
```

Si `curl` no responde, esperad medio minuto o mirad `docker compose logs app`.

### 3.4. Tráfico con el simulador

```bash
cd "$repo/simulador-usuarios"
java -jar target/simulador-usuarios.jar --duracion 4m --sesiones-hora 3000 --curva plana --velocidad 10 --zona Europe/Madrid
log="$repo/backend-java/logs/trafico.json"
wc -l < "$log"                 # unas 700 líneas
head -1 "$log"                 # JSON con ts_end, method, path, status...
antes=$(wc -l < "$log")
```

### 3.5. Del log al modelo y al plan

```bash
cd "$repo/morfeo-python"
source .venv/bin/activate
out=~/morfeo-prueba
morfeo generate --jar ../backend-java/target/bank-api-stress.jar --logs "$log" --out-dir "$out" --tz Europe/Madrid
```

Debe acabar con `Veredicto: tiempos de espera correcto, longitud de sesión correcto, transiciones correcto` y
`Plan escrito en .../plan.jmx`. El comando `awk` que imprime al final para quitar las altas del pool funciona tal
cual en Linux.

### 3.6. El plan con JMeter y lo que llega a la API

```bash
cd "$out"
export JMETER_HOME=~/tools/apache-jmeter-5.6.3
"$JMETER_HOME/bin/jmeter" -n -t plan.jmx -l results.jtl -j jmeter.log -Jhost=localhost -Jport=7070 \
  -Lorg.apache.jmeter.protocol.http.sampler.HTTPSamplerBase=ERROR
```

Al final: `summary = ... Err: 0 (0.00%)` y una línea `MORFEO: hora ...` con `0 sin empezar por falta de hilos
libres`. Lo que ha llegado a la API:

```bash
tail -n +$((antes + 1)) "$log" | python3 -c '
import collections, json, sys
rows = [json.loads(line) for line in sys.stdin]
print(len(rows), "líneas nuevas")
print(collections.Counter(r["status"] for r in rows))
print(len({r["session_id"] for r in rows}), "sesiones")'
```

El número de líneas nuevas es el de JMeter, no hay ningún `5xx` (los `409` son las altas del pool) y hay varias
sesiones distintas.

### 3.7. Apagar

```bash
cd "$repo/backend-java"
docker compose down          # down -v borra también los datos
```

## 4. La demo en el lab (Kubernetes y Grafana)

Lo mismo que los pasos 3 a 8 de [morfeo-lab/TUTORIAL.md](morfeo-lab/TUTORIAL.md). Necesita el paso 1.3 y el jar del
paso 3.1 (o compiladlo con Docker, sin Java: `docker run --rm -v "$PWD:/app" -w /app maven:3.9-eclipse-temurin-21
mvn -q -B -DskipTests package` dentro de `backend-java`).

### 4.1. El plan de la demo

```bash
cd "$repo/morfeo-python"
source .venv/bin/activate
morfeo generate --jar ../backend-java/target/bank-api-stress.jar --logs trafico.json --out-dir build --tz Europe/Madrid
morfeo jmeter build/profile.json build/endpoints.json --requests build/requests.csv \
  -o "$repo/morfeo-lab/scenarios/plan-demo-10min.jmx" --hours 8-11 --factor 20 --slot-seconds 120
deactivate
```

`trafico.json` es el log real de 24 h que va en el repositorio. El segundo comando debe decir 4 grupos (hora 08 a
11) y `Duración máxima de la prueba: 624 s`.

### 4.2. Preparar el lab

```bash
cd "$repo/morfeo-lab"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
morfeo-lab doctor
```

`doctor` debe acabar en **This machine is ready**. Con el entorno activado vale igual `morfeo-lab` que el lanzador
`./morfeo-lab` de esta carpeta. Sin activarlo, el lanzador usa el Python del sistema, que no tiene las dependencias
(`No module named 'jinja2'`).

### 4.3. Montar el lab y lanzar el plan

```bash
morfeo-lab up                          # clúster, imágenes, Prometheus y Grafana (la 1.ª vez unos 15 min)
morfeo-lab deploy bank-api             # 1 instancia de bank-api y PostgreSQL
morfeo-lab validate scenarios/
morfeo-lab run scenarios/plan-demo-10min.jmx --generators 1 --tag demo
```

Lo que debe salir, los botones de Grafana y cómo leer el resultado están en los pasos 6 y 7 de
[morfeo-lab/TUTORIAL.md](morfeo-lab/TUTORIAL.md): son iguales en Linux.

Grafana está en `http://localhost:3000`. En la forma A se abre con el navegador de Windows: Docker Desktop publica
los puertos del clúster en `localhost`. En un servidor sin escritorio, desde vuestro PC:
`ssh -L 3000:localhost:3000 -L 7071:localhost:7071 usuario@servidor` y abrid `http://localhost:3000`.
`morfeo-lab open` intenta abrir el navegador; si no hay, imprime la ruta del informe.

### 4.4. Apagar

```bash
morfeo-lab down                        # quita el servidor y JMeter
morfeo-lab down --destroy              # borra todo el lab
```

## 5. Si algo falla

| Síntoma | Causa y solución |
|---|---|
| `./morfeo-lab: Permission denied` | Copia de antes del 3 Nov 2026, cuando el lanzador no tenía permiso de ejecución en git. `git pull`, o `chmod +x morfeo-lab/morfeo-lab`, o `sh morfeo-lab/morfeo-lab …` |
| `docker: permission denied while trying to connect to the Docker daemon socket` | Falta el grupo `docker` (forma B): `sudo usermod -aG docker "$USER"` y volved a entrar |
| `docker` no existe en la terminal de Ubuntu (forma A) | Falta activar la integración con esa distribución en Docker Desktop (paso 1.2) |
| `docker: installed but not running` en `doctor` | Forma A: Docker Desktop no está abierto. Forma B: `sudo systemctl start docker` |
| `kind` o `kubectl` "command not found" | `~/.local/bin` no está en el `PATH`: cerrad y abrid la terminal, o `export PATH="$HOME/.local/bin:$PATH"` |
| Los tests del backend fallan con `Container startup failed for image postgres:16` | La imagen no se descargó a tiempo: `docker pull postgres:16` y repetid |
| `up` se para en *Creating the cluster* con `runc create failed` | El sistema usa cgroup v1 o es una máquina virtual sin anidamiento. Usad un Linux con cgroup v2 (Ubuntu 22.04 o posterior) |
| Letras con tilde salen como `?` en el simulador o en JMeter | La terminal no está en UTF-8: `export LANG=C.UTF-8` |
| `Some lab files have Windows line endings (CRLF)` | El repositorio se clonó desde Windows o en `/mnt/c`. Clonad dentro de Linux (paso 2) |

## 6. Qué se ha comprobado en Linux

El 3 Nov 2026, en Ubuntu 24.04 (Linux real, sin Windows), con OpenJDK 21, Maven 3.9, Python 3.11 y Docker 29:

| Paso | Resultado |
|---|---|
| 3.1 Tests de Java | Backend 23 de 23 y simulador 12 de 12 |
| 3.2 Tests de Python | 214 pasaron (hoy hay más tests); los saltados, por JMeter y por el test obsoleto conocido |
| 3.3 API y PostgreSQL con `docker compose` | `"status":"UP"` y `reset.sql` aplicado |
| 3.4 Simulador, 2 min a x10 | 349 peticiones, sin `5xx` |
| 3.5 `morfeo generate` | 4 endpoints, validación "correcto" y `plan.jmx` |
| 3.6 JMeter 5.6.3 contra la API | 53 peticiones, `Err: 0`, 6 sesiones distintas, las 53 en el log |
| 4.2 `./morfeo-lab --version`, `validate`, `doctor` | Funcionan; `doctor` da las instrucciones de Linux |

El paso 4.3 (`up`, `deploy` y `run` en kind) se probó con el lanzador `./morfeo` dentro de la imagen de herramientas (ver
"Estado y pendiente" en el [README](README.md)). Falta repetirlo en una máquina Linux real con `./morfeo`. El plan está en
`planes/linux.md` de la rama `registro-actual`.
