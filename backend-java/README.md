# bank-api-stress

API REST ultraligera en Javalin 6, pensada como diana de pruebas de estrés con JMeter.

## Requisitos
- JDK 17+
- Maven 3.8+

## Compilar (genera el Fat JAR ejecutable)

```bash
cd bank-api-stress
mvn clean package
```

Esto genera `target/bank-api-stress.jar`, un JAR autocontenido con todas las
dependencias (Javalin, Jackson, SLF4J, Logback) incluidas gracias al
`maven-shade-plugin`.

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

Al arrancar, se crea (o se reutiliza si ya existe) un fichero `trafico.log` en el
directorio desde el que se ejecuta el `.jar`. Cada petición HTTP, exitosa o
fallida, añade una línea con el formato:

```
TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE
```

Ejemplo:
```
2026-09-25T10:15:32.104Z | POST | /api/retirada | 400 | 2 | user_002
```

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
- `trafico.log` queda en el directorio de trabajo del proceso; bajo carga alta
  verás una línea por petición sin pérdidas, gracias al logger asíncrono
  (cola + hilo único de escritura).
- Puertos/host no son configurables por variable de entorno en esta versión:
  el puerto está fijado a `7070` en `Main.java` (`app.start(7070)`).
