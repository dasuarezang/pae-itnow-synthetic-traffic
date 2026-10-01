# bank-api-stress

API REST ultraligera en Javalin 6, pensada como diana de pruebas de estrés con JMeter.

## Requisitos
- JDK 17+
- Maven 3.8+

## Compilar (genera el Fat JAR ejecutable)

```bash
cd backend-java
mvn clean package
```

Esto ejecuta los tests y genera `target/bank-api-stress.jar`, un JAR
autocontenido con todas las dependencias (Javalin, Jackson, SLF4J, Logback)
incluidas gracias al `maven-shade-plugin`. Para compilar sin tests:
`mvn clean package -DskipTests`.

`target/` no está en git: el jar se genera en cada máquina. Los tests de
`claude-python` que usan el jar real (`test_backend_jar`, `test_integration`)
lo buscan en `backend-java/target/bank-api-stress.jar` y se saltan si no existe.

## Ejecutar

```bash
java -jar target/bank-api-stress.jar
```

El servidor arranca en `http://localhost:7070` y precarga automáticamente:

| id       | saldo inicial |
|----------|----------------|
| user_001 | 1000.00        |
| user_002 | 500.00         |
| user_003 | 2500.00        |

### Configuración

Todas las variables de entorno son opcionales:

| Variable            | Por defecto   | Uso |
|---------------------|---------------|-----|
| `PORT`              | `7070`        | puerto HTTP |
| `TRAFFIC_LOG`       | `trafico.log` | ruta del log de tráfico (relativa al directorio de trabajo) |
| `JETTY_MAX_THREADS` | `250`         | máximo de hilos de Jetty: es el techo de peticiones simultáneas que atiende el servidor |

```bash
PORT=8080 TRAFFIC_LOG=/datos/trafico.log java -jar target/bank-api-stress.jar
```

### Log de tráfico

Al arrancar, se crea (o se reutiliza si ya existe) el fichero `TRAFFIC_LOG`.
Cada petición HTTP, exitosa o fallida, añade una línea con el formato:

```
TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE
```

Ejemplo:
```
2026-09-25T10:15:32.104512Z | POST | /api/retirada | 400 | 0.734 | user_002
```

Es el formato `pipe` que lee el `log_analyzer` de MORFEO (`claude-python`).
Reglas que no se deben romper sin avisar a ese módulo:

- Siempre 6 campos separados por `|`. Si el endpoint o el id de cliente traen
  `|`, saltos de línea u otros caracteres de control, se sustituyen por `_`.
- `TIMESTAMP_ISO8601` es el **fin** de la petición, en UTC, con microsegundos.
- `TIEMPO_MS` lleva tres decimales y punto decimal.
- `ID_CLIENTE` es `UNKNOWN` si no se puede saber (por ejemplo, rutas inexistentes).
- Fichero en UTF-8.

### Códigos de respuesta

| Código | Cuándo |
|--------|--------|
| 200 / 201 | operación correcta / usuario creado |
| 400 | JSON mal formado o con tipos incorrectos, campos que faltan, cantidad no positiva, fondos insuficientes |
| 404 | cliente o ruta inexistente |
| 409 | el usuario ya existe |
| 500 | error interno (el detalle sale por la consola, no en la respuesta) |

## Pruebas rápidas con curl

```bash
# Consultar saldo
curl http://localhost:7070/api/saldo/user_001

# Ingreso
curl -X POST http://localhost:7070/api/ingreso \
  -H "Content-Type: application/json" \
  -d '{"id":"user_001","cantidad":100.50}'

# Retirada
curl -X POST http://localhost:7070/api/retirada \
  -H "Content-Type: application/json" \
  -d '{"id":"user_001","cantidad":50}'

# Crear usuario nuevo
curl -X POST http://localhost:7070/api/usuario/crear \
  -H "Content-Type: application/json" \
  -d '{"id":"user_004","saldo_inicial":300}'
```

## Notas para la prueba de estrés con JMeter

- Apunta un Thread Group de JMeter concurrente contra `POST /api/retirada` sobre
  el mismo `id` (p.ej. `user_002`, saldo 500€) con cantidades pequeñas: verás que
  el saldo nunca baja de 0 ni se corrompe, gracias a la sección crítica atómica
  en `Cuenta.retirar()`.
- El log se escribe con un logger asíncrono (cola + hilo único de escritura) que
  vuelca al disco por lotes. La cola admite 100.000 líneas pendientes. Si el disco
  no da abasto y se llena, las líneas sobrantes se descartan en lugar de agotar la
  memoria, y se avisa por consola (al primer descarte y con el total al apagar).
- `JETTY_MAX_THREADS` limita cuántas peticiones atiende el servidor a la vez. Con
  más hilos de JMeter que eso, las peticiones esperan en cola y la latencia que
  mide JMeter crece aunque `TIEMPO_MS` no lo haga (este solo mide el handler).
- Para parar el servidor sin perder las últimas líneas, usa Ctrl+C o
  `docker stop` (SIGTERM): el apagado ordenado vacía la cola del logger.
- Sobre el jar_scanner de MORFEO: lee las rutas del bytecode. Las rutas nuevas
  deben registrarse igual que las actuales, `app.get("/ruta/literal", ctx -> ...)`
  con `ctx.bodyAsClass(...)` dentro del handler. Añadir una ruta (por ejemplo un
  `/health`) cambia el conjunto de endpoints que espera `test_backend_jar`.

## Tests

```bash
mvn test
```

- `CuentaTest`: atomicidad de ingresos y retiradas con muchos hilos.
- `TrafficLoggerTest`: formato de línea, saneado, UTF-8, vaciado al apagar y
  descarte con la cola llena.
- `ApiTest`: levanta la app en un puerto libre, prueba los endpoints y los
  errores, 1.000 retiradas concurrentes por HTTP y que cada línea del log cumple
  el formato.
