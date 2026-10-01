# MORFEO: tráfico sintético a partir del uso real

Proyecto PAE de la UPC ETSETB, propuesto por ITnow. MORFEO genera pruebas de
carga (JMeter) a partir de una aplicación Java y de los logs de cómo la usan
sus usuarios.

```
 simulador-usuarios ──HTTP──> backend-java (bank-api-stress) ──> trafico.log
                                      │                              │
                                      └──── bank-api-stress.jar ─────┤
                                                                     ▼
                                       claude-python (morfeo): endpoints.json + profile.json
                                                                     │
                                                                     ▼
                                                        inyeccion-jmeter: plan .jmx
```

| Carpeta | Qué es | Lenguaje |
|---------|--------|----------|
| [`backend-java`](backend-java/README.md) | La aplicación de referencia: una API bancaria que escribe `trafico.log` | Java 21, Spring Boot 3 |
| [`simulador-usuarios`](simulador-usuarios/README.md) | Genera tráfico HTTP real contra la API, imitando a usuarios | Java 21 |
| `claude-python` (rama `python-pandas`) | Bloque de procesamiento: escanea el jar, analiza los logs y entrena el modelo de tráfico | Python |
| `inyeccion-jmeter` | Plan JMeter construido a partir del modelo | (pendiente) |
| `orquestador-python`, `infraestructura` | Orquestación y despliegue (Docker) | (pendiente) |

Este README describe la **parte Java**. El detalle de cada módulo está en su
propio README.

## Puesta en marcha

Requisitos: JDK 21+ y Maven 3.8+.

```bash
# 1. API (puerto 7070, escribe trafico.log en el directorio actual)
cd backend-java
mvn clean package
java -jar target/bank-api-stress.jar

# 2. Tráfico de usuarios (en otra terminal), un día entero
cd simulador-usuarios
mvn clean package
java -jar target/simulador-usuarios.jar --duracion 24h --zona Europe/Madrid

# 3. Del log al modelo (bloque Python, rama python-pandas)
cd claude-python
morfeo generate --jar ../backend-java/target/bank-api-stress.jar \
    --logs ../backend-java/trafico.log \
    --log-config ../backend-java/morfeo-parser.json \
    --out-dir build --tz Europe/Madrid
```

Para una prueba rápida de unos minutos, sin curva horaria:

```bash
java -jar target/simulador-usuarios.jar --duracion 3m --sesiones-hora 3000 --curva plana --velocidad 10
```

## Qué se ha hecho en la parte Java

Rama `mejoras/backend-java`. Parte del backend inicial (Javalin, Java 17) y de
la revisión de entradas que se pasó al bloque Python.

### 1. Revisión de la lista de problemas

| # | Problema | Solución |
|---|----------|----------|
| 1 | El enunciado pide Spring Boot y la app era Javalin | Migrada a **Spring Boot 3.5** (Spring MVC + Tomcat). Mismos 4 endpoints, mismos DTO, misma lógica |
| 2 | Compilaba para Java 17 y se pide Java 21 | Compila para **Java 21** |
| 3 | `.gitignore.txt` mal nombrado, con `target/` y los jar en git | Renombrado a `.gitignore`; `target/`, `trafico.log` y `dependency-reduced-pom.xml` fuera de git |
| 4 | El log no tenía `session_id` | Cookie de sesión `MORFEO_SID` y **7.ª columna** `ID_SESION` en el log |
| 5 | Solo había 3 líneas de log real | Nuevo módulo **`simulador-usuarios`** que genera tráfico real contra la API |
| 6 | Puerto y ruta del log fijos | Variables de entorno `PORT`, `TRAFFIC_LOG`, `MAX_THREADS`, `SESSION_TIMEOUT_MIN` |
| 7 | El README decía `cd bank-api-stress` | Corregido |

### 2. Log de tráfico fiable

`trafico.log` es la entrada de todo MORFEO, así que se ha revisado para que
ninguna línea se pierda ni se lea mal:

- **Inyección en el log:** un `id` con `|` o un salto de línea podía partir una
  línea o fabricar líneas falsas. Ahora se sustituyen por `_`.
- **Timestamp** de ancho fijo (UTC, microsegundos). Antes cambiaba de longitud
  según los ceros finales.
- **`TIEMPO_MS` con tres decimales.** En milisegundos enteros casi todas las
  peticiones salían como `0` o `1`. Siempre con punto decimal, aunque el
  sistema esté en español.
- **UTF-8** explícito (antes, la codificación del sistema: Windows-1252).
- **Logger bajo carga:** cola acotada (100.000 líneas) en lugar de crecer hasta
  agotar la memoria, escritura por lotes y reintento si el disco falla.
- **Códigos de error correctos:** antes cualquier excepción se respondía con
  400, así que un fallo del servidor contaba como error del cliente. Ahora es
  400 solo para el JSON inválido, 404/405/415 para lo que corresponde y 500
  para el resto, sin enseñar el mensaje interno.

### 3. Sesiones

El log trae ahora un identificador de sesión, y MORFEO reconstruye las sesiones
exactas en lugar de adivinarlas por inactividad.

- La API da una cookie `MORFEO_SID` a quien no la trae y la renueva en cada
  respuesta con `Max-Age` de 30 minutos (configurable). Tras 30 minutos sin
  peticiones, la sesión caduca.
- El servidor no guarda estado (no usa `HttpSession`): una prueba con millones
  de sesiones no consume memoria.
- Los clientes deben guardar la cookie: en JMeter, con un *HTTP Cookie Manager*.

### 4. Simulador de usuarios

Llegan sesiones según la hora del día (picos a las 10 h y a las 18-19 h). Cada
cliente se da de alta en su primera visita y recorre los endpoints con esperas
realistas. También hay retiradas sin fondos, algún JSON roto y bots que piden
rutas inexistentes. Detalle en [su README](simulador-usuarios/README.md).

### 5. Otros

- `/actuator/health` para el healthcheck de Docker. No se escribe en el log y el
  escáner de MORFEO no lo cuenta como endpoint.
- Apagado ordenado: con Ctrl+C o `docker stop` se terminan las peticiones en
  curso y se vacía el log.

### Tests

| Módulo | Tests | Qué cubren |
|--------|-------|------------|
| `backend-java` | 17 | Atomicidad de las cuentas con muchos hilos; formato y saneado del log; la app real por HTTP: endpoints, errores, sesiones, healthcheck, 1.000 retiradas concurrentes |
| `simulador-usuarios` | 12 | Opciones, curva horaria, popularidad; sesiones contra un servidor falso (cookies, alta de clientes, cuerpos válidos, bots) |

```bash
mvn test    # en backend-java o en simulador-usuarios
```

### Comprobación con el bloque Python

Se ha pasado la suite de `claude-python` (rama `python-pandas`) con el jar
nuevo: 79 tests correctos, 2 saltados y 1 fallo esperado (ver más abajo). Una
simulación de 3 minutos dio 513 peticiones y 513 líneas de log. `morfeo generate`
reconstruye las sesiones desde `session_id`, detecta los 4 endpoints y la
validación del modelo queda dentro de los umbrales.

## Contrato con el bloque Python

Lo que lee MORFEO de la parte Java, y que no se debe cambiar sin avisar:

- **El jar:** `backend-java/target/bank-api-stress.jar`, con los endpoints
  `GET /api/saldo/{id}`, `POST /api/ingreso`, `POST /api/retirada` y
  `POST /api/usuario/crear`, y los DTO `com.example.bankapi.dto.*`.
- **El log:**

  ```
  TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE | ID_SESION
  ```

  El timestamp es el **fin** de la petición. Formato completo en el
  [README del backend](backend-java/README.md#log-de-tráfico).

### Pendiente en el bloque Python antes del merge

1. `test_backend_jar` comprueba que el jar es de Java 17 (`class_versions` 61).
   Con Java 21 es 65. Es lo único que falla de su suite.
2. El formato `pipe` por defecto espera 6 columnas y el log tiene ahora 7.
   Mientras no cambie, se lee con `backend-java/morfeo-parser.json`
   (`--config` en `morfeo analyze`, `--log-config` en `morfeo generate`).
3. Su README dice que la aplicación del equipo es Javalin.

### Cambios de comportamiento a tener en cuenta

- Las peticiones `POST` necesitan `Content-Type: application/json`; si falta, la
  API responde 415 (Javalin lo aceptaba).
- `MAX_THREADS` sustituye a `JETTY_MAX_THREADS`.
- `/actuator/health` es nuevo; el resto de rutas son las de antes.
