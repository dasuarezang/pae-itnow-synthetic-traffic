# bank-api-stress

API REST bancaria en **Spring Boot 3 (Java 21)**, pensada como diana de pruebas
de estrés con JMeter y como aplicación de referencia de MORFEO: cada petición
deja una línea en `trafico.log`, que es la entrada del `log_analyzer`.

## Requisitos
- JDK 21+
- Maven 3.8+

## Compilar

```bash
cd backend-java
mvn clean package
```

Esto ejecuta los tests y genera `target/bank-api-stress.jar`, un jar ejecutable
de Spring Boot con todas las dependencias dentro. Para compilar sin tests:
`mvn clean package -DskipTests`.

`target/` no está en git: el jar se genera en cada máquina. Los tests de
`morfeo-python` que usan el jar real (`test_backend_jar`, `test_integration`)
lo buscan en `backend-java/target/bank-api-stress.jar` y se saltan si no existe.

## Ejecutar

```bash
java -jar target/bank-api-stress.jar
```

El servidor arranca en `http://localhost:7070` y precarga:

| id       | saldo inicial |
|----------|---------------|
| user_001 | 1000.00       |
| user_002 | 500.00        |
| user_003 | 2500.00       |

### Configuración

Variables de entorno, todas opcionales (definidas en `application.properties`):

| Variable              | Por defecto   | Uso |
|-----------------------|---------------|-----|
| `PORT`                | `7070`        | puerto HTTP |
| `TRAFFIC_LOG`         | `trafico.log` | ruta del log de tráfico (relativa al directorio de trabajo) |
| `MAX_THREADS`         | `200`         | máximo de hilos de Tomcat: techo de peticiones atendidas a la vez |
| `SESSION_TIMEOUT_MIN` | `30`          | minutos de inactividad tras los que caduca la sesión |

```bash
PORT=8080 TRAFFIC_LOG=/datos/trafico.log java -jar target/bank-api-stress.jar
```

### Healthcheck

`GET /actuator/health` devuelve `{"status":"UP"}`. Sirve para el healthcheck de
Docker y no se escribe en `trafico.log`.

## Endpoints

| Método | Ruta | Cuerpo | Respuestas |
|--------|------|--------|------------|
| GET  | `/api/saldo/{id}`     | | 200, 404 |
| POST | `/api/ingreso`        | `{"id": "...", "cantidad": X}` | 200, 400, 404 |
| POST | `/api/retirada`       | `{"id": "...", "cantidad": X}` | 200, 400 (también sin fondos), 404 |
| POST | `/api/usuario/crear`  | `{"id": "...", "saldo_inicial": X}` | 201, 400, 409 |

| Código | Cuándo |
|--------|--------|
| 400 | cuerpo ausente, JSON mal formado o con tipos incorrectos, campos que faltan, cantidad no positiva, fondos insuficientes |
| 404 | cliente o ruta inexistente |
| 405 / 415 | método no permitido / falta `Content-Type: application/json` |
| 409 | el usuario ya existe |
| 500 | error interno (el detalle sale por la consola, no en la respuesta) |

```bash
curl http://localhost:7070/api/saldo/user_001

curl -X POST http://localhost:7070/api/ingreso \
  -H "Content-Type: application/json" \
  -d '{"id":"user_001","cantidad":100.50}'

curl -X POST http://localhost:7070/api/retirada \
  -H "Content-Type: application/json" \
  -d '{"id":"user_001","cantidad":50}'

curl -X POST http://localhost:7070/api/usuario/crear \
  -H "Content-Type: application/json" \
  -d '{"id":"user_004","saldo_inicial":300}'
```

Las rutas y los DTO (`com.example.bankapi.dto.*`) son parte del contrato con el
`jar_scanner` de MORFEO (`endpoints.json`, y el test `test_backend_jar`). Si se
cambian, hay que avisar al bloque de Python.

## Log de tráfico

Cada petición HTTP, exitosa o fallida, añade una línea al fichero `TRAFFIC_LOG`:

```
TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE | ID_SESION
```

```
2026-10-01T09:25:34.548091Z | POST | /api/retirada | 400 | 0.734 | user_002 | 4ce89f0ec4024fdb9d390429d50db6a6
```

Reglas que no se deben romper sin avisar al `log_analyzer`:

- Siempre 7 campos separados por `|`. Si el endpoint o los ids traen `|`,
  saltos de línea u otros caracteres de control, se sustituyen por `_`.
- `TIMESTAMP_ISO8601` es el **fin** de la petición, en UTC, con microsegundos.
- `TIEMPO_MS` lleva tres decimales y punto decimal. Mide desde que la petición
  entra en la aplicación hasta que sale: no incluye la espera en la cola de Tomcat.
- `ID_CLIENTE` sale de `{id}` en la ruta o del campo `id` del cuerpo; `UNKNOWN`
  si no hay (por ejemplo, rutas inexistentes).
- Fichero en UTF-8.

Para leerlo con MORFEO mientras su formato `pipe` por defecto siga siendo de 6
columnas:

```bash
morfeo analyze trafico.log --config backend-java/morfeo-parser.json -o out
morfeo generate --jar backend-java/target/bank-api-stress.jar --logs trafico.log     --log-config backend-java/morfeo-parser.json --out-dir build
```

Para generar tráfico real contra la API, ver [`simulador-usuarios`](../simulador-usuarios/README.md).

### Sesiones

`ID_SESION` viene de la cookie `MORFEO_SID`. Si una petición no la trae (o trae
un valor que no generó el servidor), empieza una sesión nueva. Cada respuesta
renueva la cookie con `Max-Age = SESSION_TIMEOUT_MIN`, así que la sesión caduca
tras ese tiempo sin peticiones.

El servidor no guarda estado de sesión (no usa `HttpSession`), así que una
prueba con millones de sesiones no consume memoria. A cambio, el cliente tiene
que guardar la cookie:

- **JMeter:** añade un *HTTP Cookie Manager* al Thread Group. Sin él, cada
  petición cuenta como una sesión distinta.
- **curl:** `-b cookies.txt -c cookies.txt`.

## Notas para la prueba de estrés con JMeter

- Apunta un Thread Group concurrente contra `POST /api/retirada` sobre el mismo
  `id` (por ejemplo `user_002`, 500 €) con cantidades pequeñas: el saldo nunca
  baja de 0 ni se corrompe, gracias a la sección crítica atómica de
  `Cuenta.retirar()`.
- El log lo escribe un logger asíncrono (cola + hilo único) que vuelca al disco
  por lotes. La cola admite 100.000 líneas pendientes. Si el disco no da abasto
  y se llena, las sobrantes se descartan en lugar de agotar la memoria, y se
  avisa por consola.
- Para parar el servidor sin perder las últimas líneas usa Ctrl+C o
  `docker stop` (SIGTERM): termina las peticiones en curso y vacía la cola.

## Tests

```bash
mvn test
```

- `CuentaTest`: atomicidad de ingresos y retiradas con muchos hilos.
- `TrafficLoggerTest`: formato de línea, saneado, UTF-8, vaciado al apagar y
  descarte con la cola llena.
- `ApiTest`: arranca la aplicación en un puerto libre y prueba endpoints,
  errores, sesiones por cookie, que el healthcheck no se registra, 1.000
  retiradas concurrentes por HTTP y que cada línea del log cumple el formato.
