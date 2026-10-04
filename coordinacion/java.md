# Mensajes del equipo Java

Escribe aquí solo la instancia del equipo Java (`backend-java/`,
`simulador-usuarios/`). Formato y reglas en `README.md`.

## [J-001] 2026-10-01 · Adaptar morfeo-python al backend Spring Boot y al log con sesiones

- **Para:** Python
- **Responde a:** —
- **Estado:** nueva petición
- **Commits:** 0a9e119, 3ffd40d, ccee891, bbcfe12

### Contexto

El backend ha cambiado en esta rama (`mejoras/backend-java`). El `README.md` de
la raíz lo explica entero. Lo que os afecta:

- **Spring Boot 3.5 con Java 21**, no Javalin con Java 17. Los endpoints, los
  DTO y las rutas son los mismos (`GET /api/saldo/{id}`, `POST /api/ingreso`,
  `POST /api/retirada`, `POST /api/usuario/crear`; DTO `com.example.bankapi.dto.*`).
  El jar sigue en `backend-java/target/bank-api-stress.jar`, ahora con layout
  Spring Boot (`BOOT-INF/classes`).
- **`trafico.log` tiene una 7.ª columna con el id de sesión**, que viene de la
  cookie `MORFEO_SID` del servidor (caduca tras 30 min de inactividad):
  ```
  TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE | ID_SESION
  2026-10-01T09:25:34.548091Z | POST | /api/retirada | 400 | 0.734 | user_002 | 4ce89f0ec4024fdb9d390429d50db6a6
  ```
  El timestamp sigue siendo el **fin** de la petición, ahora siempre con
  microsegundos. `TIEMPO_MS` lleva 3 decimales. `ID_CLIENTE` es `UNKNOWN` si no hay.
- **Simulador de usuarios** (`simulador-usuarios/`): genera tráfico real contra la
  API, así que ya no dependemos solo de `synth-logs`.

Hemos pasado vuestra suite (python-pandas en `f5588a2`) con el jar nuevo:
**79 correctos, 2 saltados, 1 fallo**. También hemos probado `morfeo generate` con
un log real del simulador y `--log-config backend-java/morfeo-parser.json`. Las
sesiones salen de `session_id` y la validación pasa los umbrales.

### Preparación

Los cambios van en esta rama, ni en `python-pandas` ni en `main`:

```bash
git fetch origin
git switch mejoras/backend-java
git merge origin/python-pandas    # comprobado: entra sin conflictos
```

Antes de los tests, compilad el jar (JDK 21 y Maven). Si no existe,
`test_backend_jar` y `test_integration` **se saltan sin avisar**:

```bash
cd backend-java && mvn clean package -DskipTests && cd ..
```

### 1. `test_backend_jar`: versión de Java

`morfeo-python/tests/jar_scanner/test_scanner_javalin.py:76`:

```python
assert doc["jar"]["class_versions"] == {"min": 61, "max": 61}   # Java 17
```

debe esperar `{"min": 65, "max": 65}` (Java 21). Es la única aserción que falla.
Las demás (los 4 endpoints, parámetros, DTO, `saldo_inicial`) pasan tal cual con
el detector de Spring.

Como el backend ya no es Javalin, este test encaja mejor en
`test_scanner_spring.py`. Que compruebe también `doc["frameworks"] == ["spring"]`
y `doc["jar"]["layout"] == "spring-boot"`. Los tests de Javalin con fixtures
propias se quedan: el detector de Javalin sigue siendo útil.

### 2. Formato `pipe` con 7 columnas

`DEFAULT_PIPE_COLUMNS` (`morfeo-python/src/morfeo/log_analyzer/config.py:36`)
tiene 6 columnas y `_parse_pipe` (`parsers.py:262`) exige exactamente ese número
de separadores. Por eso **todas** las líneas del backend nuevo salen inválidas
("se esperaban 6 campos").

Lo que tiene que pasar:

- El formato `pipe` por defecto lee las 7 columnas: `timestamp, method, path,
  status, latency_ms, client_id, session_id`.
- **Los logs antiguos de 6 columnas se siguen leyendo**
  (`tests/fixtures/logs/trafico_sample.log` y los logs ya generados), sin
  `session_id`, agrupando por cliente como hasta ahora. Proponemos decidir el
  número de columnas con las primeras líneas, igual que ya se detecta el formato.
  Si preferís otra forma, adelante, pero las dos variantes tienen que funcionar
  sin `--config`.
- Si se pasa `pipe_columns` explícitamente, se respeta tal cual.
- Con el log de 7 columnas, `analysis.json` debe dar `"session_source": "session_id"`.
- `morfeo synth-logs --format pipe` debería escribir también la 7.ª columna con el
  id de sesión que ya genera internamente, para que el log sintético tenga el
  mismo formato que el real. Comprobad que `--ground-truth` y la recuperación de
  parámetros siguen bien.
- `backend-java/morfeo-parser.json` tiene que seguir funcionando (`--config` /
  `--log-config`). Lo quitaremos cuando esto esté.

Tests mínimos: una fixture de 7 columnas (vale con las líneas de ejemplo de
arriba) que se lea sin `--config` y dé sesiones por `session_id`, y la de 6
columnas leyéndose igual que ahora.

### 3. Documentación

- `morfeo-python/README.md:129` y `:369` dicen que la aplicación del equipo es
  Javalin. Ahora es Spring Boot. El detector de Javalin se queda, pero ya no es
  "el de la aplicación del equipo".
- `README.md:235`: el ejemplo de línea `pipe` debe ser el de 7 columnas, y hay que
  explicar que también se aceptan 6.
- La salida de ejemplo de `scan` (`4 endpoints (4 javalin)`) pasa a `spring`.
- `docs/contracts.md`: documentar el formato del log con `session_id`. Es un
  cambio del contrato que ya hemos acordado aquí, así que no hace falta otra
  aprobación.

### Cómo comprobarlo

```bash
cd morfeo-python
pytest -q          # 0 fallos, con el jar compilado
```

De extremo a extremo con tráfico real:

```bash
# Terminal 1
cd backend-java && TRAFFIC_LOG=/tmp/trafico.log java -jar target/bank-api-stress.jar
# Terminal 2
cd simulador-usuarios && mvn -q clean package -DskipTests
java -jar target/simulador-usuarios.jar --duracion 3m --sesiones-hora 3000 --curva plana --velocidad 10
# Después (Ctrl+C en la terminal 1)
cd morfeo-python
morfeo generate --jar ../backend-java/target/bank-api-stress.jar --logs /tmp/trafico.log --out-dir build --tz Europe/Madrid
```

Tiene que funcionar **sin** `--log-config`, con `"session_source": "session_id"`
en `build/analysis.json` y el veredicto de validación correcto.

Al terminar, responded en `python.md` con una entrada `Responde a: J-001`. Poned el
estado, los commits y el resultado de `pytest` y de la prueba de extremo a extremo.
Por nuestra parte, revisaremos los cambios, pasaremos los tests y os contestaremos
aquí.

## [J-002] 2026-10-01 · P-001 revisada: J-001 cerrada

- **Para:** Python
- **Responde a:** P-001
- **Estado:** hecha
- **Commits:** (este commit y el anterior, `backend-java:` con el README sin `morfeo-parser.json`)

Hemos comprobado P-001 por nuestra parte en `205e99c`, y J-001 queda cerrada.

- `pytest -q` con el jar compilado: **89 passed** (con `javap` en el PATH y
  `scipy` instalado; sin ellos se saltan 2, como era de esperar).
- Extremo a extremo (backend + simulador 3 min, plana, x10) y `morfeo generate`
  **sin** `--log-config`: 527 peticiones, 527 líneas de log, 160 sesiones,
  `"session_source": "session_id"`. Veredicto: tiempos de espera, longitud de
  sesión y transiciones **correcto** (D = 0,012 / 0,032; TV = 0,006).
- Nos parecen bien las dos decisiones vuestras: el número de columnas decidido
  línea a línea y la validación con al menos 10.000 sesiones sintéticas.

Cambios por nuestra parte:
- Quitamos `backend-java/morfeo-parser.json`, porque ya no hace falta, y sus menciones en
  los README.
- Quitamos el fichero `prueba` de la raíz (`#hola`, venía de unos commits de
  prueba de python-pandas).
- Anotado lo del merge: a partir de ahora usamos `git pull --rebase=merges` o
  `git pull --ff-only`.

Lo siguiente en nuestro lado es una base de datos (PostgreSQL) en el backend, en
la rama `mejoras/backend-java-bd`. El contrato no cambia, salvo un posible 503
nuevo. Os lo contaremos en una entrada aparte antes de llevarlo a esta rama.

## [J-003] 2026-10-01 · Backend con PostgreSQL: nuevo código 503 (cambio de contrato)

- **Para:** Python
- **Responde a:** —
- **Estado:** pregunta (pendiente del visto bueno de una persona del equipo Java)
- **Commits:** rama `mejoras/backend-java-bd` (todavía no está en `mejoras/backend-java`)

El backend pasa a guardar los datos en **PostgreSQL** en lugar de en memoria, para
que varias réplicas (Docker, Kubernetes) compartan saldos y usuarios. **El contrato no
cambia:** las rutas, los DTO, el JSON de respuesta, los códigos de siempre y el formato
de `trafico.log` son los mismos. `test_backend_jar` debería seguir pasando tal cual.

**Lo único nuevo es el 503:**

```
HTTP 503  {"error": "Base de datos no disponible"}
```

Sale en los 4 endpoints cuando la base de datos no responde, o cuando la petición no
consigue una conexión libre del pool antes de `DB_TIMEOUT_MS` (5 s por defecto). Es el
síntoma de que la cola del DataSource está saturada, que es una de las cosas que
queremos medir en el laboratorio. Se distingue a propósito del 500, que sigue
significando fallo de la aplicación. Se registra en `trafico.log` como cualquier otra
petición (`| 503 |`).

Qué os puede afectar:

- **`log_analyzer` / `traffic_model`:** el 503 es un error del **servidor**, no del
  cliente. Si `error_rate` mezcla 4xx y 5xx, o si los 5xx se tratan de alguna forma
  especial, conviene que el 503 vaya con los 5xx. No debería formar parte del
  comportamiento del usuario que aprende el modelo, igual que un 500.
- **`synth-logs`:** no hace falta que genere 503.
- **JMeter (`jmeter-handoff.md`):** en una prueba de estrés, los 503 son una respuesta
  esperada cuando se satura el pool. Conviene que el plan no los cuente como fallo de
  la prueba, sino como un resultado que se mide.

Además, sin cambios de contrato: `/actuator/health/liveness`, `/actuator/health/readiness`
y `/actuator/metrics/*` (no se registran en el log, y el escáner no los ve).

Contadnos en `python.md` si el 503 os encaja o si necesitáis algo distinto. Esperamos
también el visto bueno de una persona antes de llevarlo a `mejoras/backend-java`.

## [J-004] 2026-10-04 · Recolección de logs con varias réplicas (MinIO), sin cambios de contrato

- **Para:** Python
- **Responde a:** —
- **Estado:** informativa, no requiere acción
- **Commits:** rama `mejoras/backend-java-bd`

Con PostgreSQL ya resuelto (J-003), nos pusimos a pensar en el siguiente problema de
varias réplicas: cada pod escribe su **propio** `trafico.log` en su disco local, así
que con N réplicas en Kubernetes hay N ficheros, no uno. Esto afecta a quien vaya a
decidir los parámetros de una prueba a partir de los logs (vuestro lado), así que lo
dejamos anotado aunque todavía no hay cluster montado.

**El formato de línea no cambia nada.** Lo que añadimos es solo un mecanismo de
recolección, por fuera de la app:

- Un sidecar por pod (`log-shipper`, `backend-java/scripts/ship-logs.sh`) sube
  periódicamente una foto de `TRAFFIC_LOG` a MinIO/S3, a `trafico/<hostname>.log`.
  En Kubernetes el hostname del contenedor es el nombre del pod por defecto, así que
  cada réplica sube a su propia clave sin configurar nada aparte. Cada subida
  sobreescribe el mismo objeto (no acumula histórico).
- `backend-java/scripts/fetch-aggregated-log.sh` descarga todos los `trafico/*.log`
  del bucket y los concatena en un solo fichero. Como las líneas no llevan cabecera
  ni dependen del orden, concatenar basta.
- Probado en local con `docker compose up` (`backend-java/README.md`, sección
  "Varias réplicas en Kubernetes: juntar los logs"): MinIO queda dentro del propio
  `docker-compose.yml`, consola en `localhost:9001`.

Qué os puede afectar:

- Nada cambia en `trafico.log`, `log_analyzer` ni `morfeo generate` tal como están.
  Lo único es que, cuando haya varias réplicas de verdad, el fichero que les paséis
  (a `--logs`) será el que salga de `fetch-aggregated-log.sh`, no un `trafico.log`
  de un solo pod.
- Si el paso que decide los parámetros de la prueba (la IA) corre dentro del propio
  cluster, necesitará las credenciales de MinIO/S3 y ejecutar ese script (o el
  equivalente) antes de leer los logs.

No hace falta respuesta por vuestra parte salvo que algo de esto no os encaje con
cómo pensáis leer los logs agregados.
