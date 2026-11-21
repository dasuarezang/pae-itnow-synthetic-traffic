# MORFEO: tráfico sintético a partir del uso real

Proyecto PAE de la UPC ETSETB, propuesto por ITnow. MORFEO genera pruebas de
carga (JMeter) a partir de una aplicación Java y de los logs de cómo la usan
sus usuarios.

```
 simulador-usuarios ──HTTP──> backend-java (bank-api-stress) ──> trafico.json
                                      │                              │
                                      └──── bank-api-stress.jar ─────┤
                                                                     ▼
                                       morfeo-python (morfeo): endpoints.json + profile.json
                                                                     │
                                                                     ▼
                                                          plan.jmx (morfeo jmeter)
```

| Carpeta | Qué es | Lenguaje |
|---------|--------|----------|
| [`backend-java`](backend-java/README.md) | La aplicación de referencia: una API bancaria con PostgreSQL que escribe `trafico.json` | Java 21, Spring Boot 3, PostgreSQL 16 |
| [`simulador-usuarios`](simulador-usuarios/README.md) | Genera tráfico HTTP real contra la API, imitando a usuarios | Java 21 |
| [`morfeo-python`](morfeo-python/README.md) | Bloque de procesamiento: escanea el jar, analiza los logs, entrena el modelo de tráfico y genera el plan de JMeter (`.jmx`) | Python |
| [`morfeo-lab`](morfeo-lab/README.md) | El lab: despliega **una instancia** de la API en Kubernetes (kind sobre Docker), ejecuta los `.jmx` con JMeter y mide con Prometheus y Grafana | Python |
| `docker/` | La imagen de herramientas (`morfeo/tools`) que usan los lanzadores: Python, kubectl, kind y el cliente de Docker | Docker |
| `orquestador-python`, `infraestructura` | Orquestación y despliegue | (pendiente: aún no existen) |

Guías, según lo que se quiera hacer:

| Quiero... | Guía |
|---|---|
| La **demo de 10 minutos** en el lab (Docker, Kubernetes y Grafana). Solo hay una instancia del servidor (bank-api), que recibe todas las peticiones de JMeter | [morfeo-lab/TUTORIAL.md](morfeo-lab/TUTORIAL.md) |
| Hacer **pruebas de estrés** (usuarios a la vez, rotura por endpoint) | [morfeo-lab/README.md](morfeo-lab/README.md), sección 5 |
| **Comprobar el código** (tests, API, simulador, plan de JMeter) en Windows | [docs/TUTORIAL-WINDOWS.md](docs/TUTORIAL-WINDOWS.md) |
| Hacer todo lo anterior en **Linux** (servidor, PC o Ubuntu dentro de WSL), con bash | [LINUX.md](LINUX.md) |
| Usar MORFEO en un PC **sin internet** | `lab bundle` y `load`, más abajo |

El estado de las ramas, los informes técnicos de cada parte y el registro de
trabajo están en la rama `registro-actual` (ver "Estado y pendiente").

## MORFEO con solo Docker (cualquier PC, sin instalar nada más)

Para **usar** MORFEO (generar el plan y ejecutarlo en el lab) basta con
**Docker**: Docker Desktop en Windows y macOS, Docker Engine en Linux. Python,
kind, kubectl, JMeter, Prometheus y Grafana van dentro de imágenes. Los
lanzadores de la raíz arrancan la imagen de herramientas (`docker/`) con esta
carpeta montada y el Docker de la máquina:

| Sistema | Lanzador |
|---|---|
| Windows (PowerShell o CMD) | `.\morfeo.cmd` |
| Linux y macOS (también Mac con chip Apple) | `./morfeo` |

```powershell
.\morfeo.cmd morfeo synth-logs --days 7 --sessions-per-day 2000 --tz Europe/Madrid -o morfeo-python/trafico.json
.\morfeo.cmd morfeo generate --jar backend-java/target/bank-api-stress.jar --logs morfeo-python/trafico.json --out-dir morfeo-python/build --tz Europe/Madrid
.\morfeo.cmd morfeo jmeter morfeo-python/build/profile.json morfeo-python/build/endpoints.json --requests morfeo-python/build/requests.csv -o morfeo-lab/scenarios/plan-demo-10min.jmx --hours 8-11 --factor 20 --slot-seconds 120
.\morfeo.cmd lab up
.\morfeo.cmd lab deploy bank-api
.\morfeo.cmd lab run morfeo-lab/scenarios/plan-demo-10min.jmx --generators 1 --tag demo
```

Para una **prueba de estrés**, con los usuarios a la vez regulados en vivo desde un
panel, el plan se genera con `morfeo jmeter --mode live` y se lanza con
`lab stress <plan> [--auto]` (detalle en [morfeo-lab/README.md](morfeo-lab/README.md)).

`morfeo …` es el bloque Python y `lab …` el lab (los mismos comandos que
`morfeo-lab`: `doctor`, `up`, `deploy`, `validate`, `run`, `stress`, `stop`, `kill`,
`open`, `report`, `compare`, `status`, `dashboard`, `down`, `resources`, `bundle`). Grafana sigue en <http://localhost:3000> y el botón Stop
funciona igual. También: `test` (los tests de los dos módulos) y `shell` (una
terminal con kubectl, kind y docker). Las rutas relativas funcionan como
siempre; las absolutas tienen que estar dentro de esta carpeta o de la carpeta
actual.

**Sin internet** (un pendrive): en un PC con internet,
`.\morfeo.cmd lab bundle --arch amd64,arm64` escribe en `dist/` una carpeta por
arquitectura con todas las imágenes, el código y el `.jar` de bank-api (1,2 a
1,3 GB cada una). `amd64` es para PCs con Windows o Linux y Macs con Intel;
`arm64`, para Macs con chip Apple. En el otro PC: descomprimir
`morfeo-src.zip`, `.\morfeo.cmd load <carpeta>` (o `./morfeo load`) y los
comandos de arriba, que ya no descargan nada. Las instrucciones van en el
`LEEME.txt` de cada carpeta.

Para **desarrollar** MORFEO (Java, Maven, JMeter local) sigue haciendo falta la
instalación de las secciones siguientes. Si en un mismo PC se alterna entre el
lanzador y una instalación sin contenedores, el clúster que crea uno no lo ve el
`kubectl` del otro hasta ejecutar una vez `kind export kubeconfig --name morfeo`
en este último.

## Puesta en marcha (instalación sin contenedores)

Requisitos: JDK 21+, Maven 3.8+ y Docker (PostgreSQL y tests del backend).
La instalación en Windows, paso a paso, está en
[docs/TUTORIAL-WINDOWS.md](docs/TUTORIAL-WINDOWS.md) y la de Linux en
[LINUX.md](LINUX.md).

```bash
# 1. PostgreSQL + API (puerto 7070, log en backend-java/logs/trafico.json)
cd backend-java
mvn clean package
docker compose up -d --build
docker compose exec -T postgres psql -U banco -d banco < db/reset.sql   # datos iniciales

# 2. Tráfico de usuarios (en otra terminal), un día entero
cd simulador-usuarios
mvn clean package
java -jar target/simulador-usuarios.jar --duracion 24h --zona Europe/Madrid

# 3. Del log al modelo (bloque Python)
cd morfeo-python
pip install -e ".[dev]"
morfeo generate --jar ../backend-java/target/bank-api-stress.jar \
    --logs ../backend-java/logs/trafico.json \
    --out-dir build --tz Europe/Madrid
```

Para una prueba rápida de unos minutos, sin curva horaria:

```bash
java -jar target/simulador-usuarios.jar --duracion 3m --sesiones-hora 3000 --curva plana --velocidad 10
```

`--velocidad 10` divide las esperas entre 10: sirve para comprobar que todo
funciona, no para entrenar el modelo.

## Documentación de cada parte

| Parte | Documentos |
|---|---|
| Backend | [backend-java/README.md](backend-java/README.md): endpoints, configuración, las dos colas, probes y formato del log |
| Simulador | [simulador-usuarios/README.md](simulador-usuarios/README.md) |
| Bloque Python | [morfeo-python/README.md](morfeo-python/README.md); [contratos entre fases](morfeo-python/docs/contracts.md); [el plan de JMeter](morfeo-python/docs/jmeter.md); [muestras del escáner](morfeo-python/scanner-samples/README.md) |
| Lab | [morfeo-lab/README.md](morfeo-lab/README.md) (en inglés); [tutorial de la demo](morfeo-lab/TUTORIAL.md); [CHANGELOG](morfeo-lab/CHANGELOG.md); [docs/](morfeo-lab/docs/) |
| Historia del canal Java↔Python | [coordinacion/](coordinacion/README.md) (cerrado) |

## Contrato con el bloque Python

Lo que lee MORFEO de la parte Java, y que no se debe cambiar sin avisar:

- **El jar:** `backend-java/target/bank-api-stress.jar`, con los endpoints
  `GET /api/saldo/{id}`, `POST /api/ingreso`, `POST /api/retirada` y
  `POST /api/usuario/crear`, y los DTO `com.example.bankapi.dto.*`.
- **El log** (`trafico.json`, JSON Lines: un objeto por petición, con las claves en este orden):

  ```
  {"ts_end":"2026-10-01T09:25:34.548091Z","method":"POST","path":"/api/retirada","status":400,"latency_ms":0.734,"client_id":"user_002","session_id":"4ce89f0ec4024fdb9d390429d50db6a6"}
  ```

  `ts_end` es el **fin** de la petición. Formato completo en
  [`morfeo-python/docs/contracts.md`](morfeo-python/docs/contracts.md#1b-traficojson-backend-entrada-de-log_analyzer)
  y en el [README del backend](backend-java/README.md#log-de-tráfico). MORFEO
  también lee el formato anterior de líneas separadas por `|` (`trafico.log`).

Comportamientos a tener en cuenta:

- Las peticiones `POST` necesitan `Content-Type: application/json`; si falta, la
  API responde 415.
- La API responde **503** cuando la base de datos no responde o no queda una
  conexión libre del pool a tiempo (`DB_TIMEOUT_MS`). En una prueba de estrés es
  un resultado que se mide (el pool saturado), no un fallo del plan. MORFEO lo
  cuenta como error de servidor, no como error de cliente.
- Los planes JMeter necesitan un *HTTP Cookie Manager* (cookie `MORFEO_SID`): sin
  él, cada petición cuenta como una sesión distinta.
- Los datos están en PostgreSQL y no se borran al arrancar; antes de cada
  experimento se restauran con `backend-java/db/reset.sql` (el lab lo hace solo
  antes de cada escenario).

## Tests

| Módulo | Comando | Notas |
|---|---|---|
| `backend-java` | `mvn test` | 23 tests; necesitan Docker (Testcontainers levanta un PostgreSQL) |
| `simulador-usuarios` | `mvn test` | 12 tests |
| `morfeo-python` | `python -m pytest` | más de 200 tests; los que usan JMeter o el jar del backend se saltan si faltan (`JMETER_HOME`, `mvn package`) |
| `morfeo-lab` | `python -m unittest discover -s tests` | más de 300 tests; los que ejecutan JMeter de verdad se saltan sin `JMETER_HOME` |
| los dos módulos Python, con solo Docker | `.\morfeo.cmd test` / `./morfeo test` | |

## Estado y pendiente

Estado a 21 de noviembre de 2026 (`main`, lab 1.6.1). Funciona la cadena completa:
simulador → `trafico.json` → `morfeo generate` → `.jmx` → lab en Kubernetes con
Grafana, incluido el modo estrés en usuarios a la vez con el informe de qué
endpoints se rompen primero. Comprobada en Windows y en Ubuntu 24.04 (Linux real).

Pendiente:

- **Volumen real.** El proyecto pide validar el modelo con 10.000 sesiones o más;
  el log de 24 h que hay tiene 5.521. La prueba rápida (`--velocidad 10`) no sirve
  para esto.
- **Que el plan reproduce el tráfico real, con números.** Ejecutar un plan largo,
  quitar las altas del pool del log, pasarlo por `morfeo analyze` y `validate` y
  comparar con el `profile.json` original.
- **Linux real con `./morfeo` y un Mac con chip Apple.** El paquete arm64 está
  construido y probado emulado, pero no con `./morfeo load`, `lab up`, `deploy` y
  la demo en un Mac real.
- **Visto bueno del equipo Java a `contracts.md`.** El escáner multi-framework
  (`analyzer-spring`, ya en `main`) añadió valores nuevos de `framework`
  (`jaxrs`, `micronaut`).
- **Destino PRE de ITnow.** Preguntar por sus logs, métricas y permisos antes de
  diseñar el orquestador y la infraestructura (`orquestador-python`,
  `infraestructura`, aún sin empezar).
- **Criterios de aceptación.** Los del PAE y de ITnow no están en el repositorio:
  contrastar el resultado con ellos.
- **Test obsoleto.** `morfeo-python/tests/log_analyzer/test_log_parsers.py` busca
  `backend-java/morfeo-parser.json`, que ya no existe, y por eso se salta.
- **Opcional:** un script que pase `summary.json` a un modelo grande y devuelva el
  análisis.

### Ramas, informes y registro

Cada cambio se hace en una rama, con su informe técnico y una entrada en el
registro, y se fusiona en `main` con el visto bueno de una persona. Todo eso vive
en la rama `registro-actual` (sin código, sin historia común con `main`):

```bash
git fetch origin
git show origin/registro-actual:README.md      # protocolo, estado de las ramas, tabla de informes
git show origin/registro-actual:REGISTRO.md    # qué se hizo en cada cambio, con pruebas
```

`main` es la base. Ya están fusionadas `boton-rojo`, `boton-kill`, `modo-estres`,
`estres-usuarios`, `analyzer-spring`, `linux`, `portabilidad`, `recursos-lab`,
`lanzador-windows`, `grafana-en-vivo`, `vigilante-robusto`,
`resources-cpu-reservada` y `logo`.
