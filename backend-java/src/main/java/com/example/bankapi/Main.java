package com.example.bankapi;

import com.example.bankapi.dto.CrearUsuarioRequest;
import com.example.bankapi.dto.MovimientoRequest;
import com.example.bankapi.logging.TrafficLogger;
import com.example.bankapi.model.Cuenta;
import com.example.bankapi.repository.BancoRepository;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.javalin.Javalin;
import io.javalin.http.Context;
import io.javalin.http.HttpStatus;
import org.eclipse.jetty.util.thread.QueuedThreadPool;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.math.BigDecimal;
import java.nio.file.Path;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * API REST ultraligera pensada como "diana" de pruebas de estrés con JMeter.
 *
 * - Persistencia 100% en memoria (ConcurrentHashMap), sin base de datos externa.
 * - Dinero representado con BigDecimal (nunca double) para precisión financiera exacta.
 * - Retiradas atómicas y thread-safe (ver Cuenta.retirar()).
 * - Middleware global (before/after) que mide el tiempo de cada petición y escribe una
 *   traza en trafico.log de forma asíncrona (ver TrafficLogger).
 *
 * Configuración por variables de entorno (todas opcionales):
 *   PORT               puerto HTTP (7070)
 *   TRAFFIC_LOG        ruta del log de tráfico (trafico.log en el directorio de trabajo)
 *   JETTY_MAX_THREADS  tamaño máximo del pool de hilos de Jetty (250)
 *
 * Nota: el jar_scanner de MORFEO lee las rutas del bytecode. Las rutas deben seguir
 * registrándose como app.get("/literal", ctx -> ...) con ctx.bodyAsClass(...) dentro
 * del propio handler.
 */
public class Main {

    private static final Logger LOG = LoggerFactory.getLogger(Main.class);

    // Claves usadas para pasar datos entre el handler de la ruta y el middleware "after"
    private static final String ATTR_START_TIME = "startTime";
    private static final String ATTR_CLIENT_ID = "clientId";

    private static final int PUERTO_POR_DEFECTO = 7070;
    private static final int MAX_HILOS_POR_DEFECTO = 250;
    private static final int MIN_HILOS = 8;
    private static final int HILO_INACTIVO_MS = 60_000;

    private static final ObjectMapper MAPPER = new ObjectMapper();

    public static void main(String[] args) {
        int puerto = leerEnteroEntorno("PORT", PUERTO_POR_DEFECTO);
        int maxHilos = leerEnteroEntorno("JETTY_MAX_THREADS", MAX_HILOS_POR_DEFECTO);
        Path ficheroLog = Path.of(System.getenv().getOrDefault("TRAFFIC_LOG", "trafico.log"));

        // 1. Precarga de los 3 clientes ficticios exigidos
        BancoRepository repositorio = new BancoRepository();
        repositorio.precargarDatos();

        TrafficLogger trafficLogger = new TrafficLogger(ficheroLog);
        Javalin app = crearApp(repositorio, trafficLogger, maxHilos);

        // Apagado ordenado: primero se deja de aceptar peticiones y después se vacía
        // la cola del logger, para no perder las últimas líneas.
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            app.stop();
            trafficLogger.shutdown();
        }));

        app.start(puerto);
        LOG.info("Log de tráfico en {}", ficheroLog.toAbsolutePath());
    }

    /**
     * Construye la aplicación sin arrancarla. Separado de main() para poder levantarla
     * en los tests con otro repositorio, otro fichero de log y un puerto libre.
     */
    public static Javalin crearApp(BancoRepository repositorio, TrafficLogger trafficLogger, int maxHilos) {

        // 2. Javalin con un pool de hilos explícito: su tamaño es el techo de concurrencia
        //    que verá JMeter, así que conviene fijarlo a propósito y no por defecto.
        Javalin app = Javalin.create(config -> {
            config.showJavalinBanner = false;
            QueuedThreadPool pool = new QueuedThreadPool(maxHilos, Math.min(MIN_HILOS, maxHilos), HILO_INACTIVO_MS);
            pool.setName("jetty-http");
            config.jetty.threadPool = pool;
        });

        // 3. Middleware GLOBAL "before": se ejecuta antes de CUALQUIER ruta.
        //    Guardamos el instante de inicio (en nanosegundos, para máxima precisión)
        //    como atributo del contexto de la petición.
        app.before(ctx -> ctx.attribute(ATTR_START_TIME, System.nanoTime()));

        // 4. Definición de endpoints
        registrarRutas(app, repositorio);

        // 5. Middleware GLOBAL "after": se ejecuta tras CUALQUIER petición, tanto si
        //    terminó en éxito como si terminó en error (400/404/500...). Es aquí donde
        //    se calcula la duración y se escribe la línea en trafico.log.
        app.after(ctx -> registrarTrafico(ctx, trafficLogger));

        // 6. Manejo de excepciones. app.after() se ejecuta igualmente aunque el handler
        //    lance una excepción, por lo que la petición queda registrada en el log.
        //    - JSON mal formado o con tipos incorrectos: error del cliente -> 400.
        //    - Cualquier otra cosa es un fallo nuestro -> 500, para que no se cuente como
        //      error del cliente en el análisis de tráfico. El detalle va a la consola,
        //      no a la respuesta.
        app.exception(JsonProcessingException.class, (e, ctx) -> cuerpoInvalido(ctx));
        app.exception(NullPointerException.class, (e, ctx) -> {
            // Con un cuerpo "null" (JSON válido), Javalin 6 lanza un NullPointerException
            // dentro de bodyAsClass() en lugar de devolver null.
            if (vieneDeLeerElCuerpo(e)) {
                cuerpoInvalido(ctx);
            } else {
                errorInterno(ctx, e);
            }
        });
        app.exception(Exception.class, (e, ctx) -> errorInterno(ctx, e));

        return app;
    }

    private static void cuerpoInvalido(Context ctx) {
        ctx.status(HttpStatus.BAD_REQUEST);
        ctx.json(Map.of("error", "Cuerpo JSON inválido o con tipos incorrectos"));
    }

    private static void errorInterno(Context ctx, Exception e) {
        LOG.error("Error no controlado en {} {}", ctx.method(), ctx.path(), e);
        ctx.status(HttpStatus.INTERNAL_SERVER_ERROR);
        ctx.json(Map.of("error", "Error interno del servidor"));
    }

    private static boolean vieneDeLeerElCuerpo(Exception e) {
        for (StackTraceElement frame : e.getStackTrace()) {
            if (frame.getClassName().startsWith("io.javalin.json.")) {
                return true;
            }
        }
        return false;
    }

    // ---------------------------------------------------------------------
    // Rutas
    // ---------------------------------------------------------------------

    private static void registrarRutas(Javalin app, BancoRepository repositorio) {

        // GET /api/saldo/{id} -> devuelve el saldo actual. 404 si no existe.
        app.get("/api/saldo/{id}", ctx -> {
            String id = ctx.pathParam("id");
            ctx.attribute(ATTR_CLIENT_ID, id);

            Cuenta cuenta = repositorio.obtener(id);
            if (cuenta == null) {
                ctx.status(HttpStatus.NOT_FOUND);
                ctx.json(Map.of("error", "Cliente no encontrado", "id", id));
                return;
            }
            ctx.json(respuestaSaldo(cuenta));
        });

        // POST /api/ingreso -> {"id": "...", "cantidad": X}
        app.post("/api/ingreso", ctx -> {
            MovimientoRequest req = ctx.bodyAsClass(MovimientoRequest.class);

            Cuenta cuenta = validarCuentaYCantidad(ctx, req, repositorio);
            if (cuenta == null) return; // la respuesta de error ya se ha escrito

            cuenta.ingresar(req.getCantidad());
            ctx.status(HttpStatus.OK);
            ctx.json(respuestaSaldo(cuenta));
        });

        // POST /api/retirada -> {"id": "...", "cantidad": X}. 400 si no hay fondos.
        app.post("/api/retirada", ctx -> {
            MovimientoRequest req = ctx.bodyAsClass(MovimientoRequest.class);

            Cuenta cuenta = validarCuentaYCantidad(ctx, req, repositorio);
            if (cuenta == null) return;

            // Operación atómica: consultar saldo y descontar ocurre en una única
            // sección crítica dentro de Cuenta.retirar(), sin ventana para race conditions.
            boolean exito = cuenta.retirar(req.getCantidad());
            if (!exito) {
                ctx.status(HttpStatus.BAD_REQUEST);
                ctx.json(Map.of(
                        "error", "Fondos insuficientes",
                        "id", req.getId(),
                        "saldo_actual", cuenta.getSaldo()
                ));
                return;
            }

            ctx.status(HttpStatus.OK);
            ctx.json(respuestaSaldo(cuenta));
        });

        // POST /api/usuario/crear -> {"id": "...", "saldo_inicial": X}
        app.post("/api/usuario/crear", ctx -> {
            CrearUsuarioRequest req = ctx.bodyAsClass(CrearUsuarioRequest.class);

            ctx.attribute(ATTR_CLIENT_ID, req.getId());

            if (req.getId() == null || req.getId().isBlank()) {
                ctx.status(HttpStatus.BAD_REQUEST);
                ctx.json(Map.of("error", "El campo 'id' es obligatorio"));
                return;
            }
            if (req.getSaldoInicial() == null || req.getSaldoInicial().compareTo(BigDecimal.ZERO) < 0) {
                ctx.status(HttpStatus.BAD_REQUEST);
                ctx.json(Map.of("error", "El campo 'saldo_inicial' debe ser un número >= 0"));
                return;
            }

            boolean creado = repositorio.crear(req.getId(), req.getSaldoInicial());
            if (!creado) {
                ctx.status(HttpStatus.CONFLICT);
                ctx.json(Map.of("error", "El usuario ya existe", "id", req.getId()));
                return;
            }

            ctx.status(HttpStatus.CREATED);
            ctx.json(respuestaSaldo(repositorio.obtener(req.getId())));
        });
    }

    /**
     * Validación común a /api/ingreso y /api/retirada: existencia del cliente y
     * cantidad numérica positiva. Si algo falla, escribe la respuesta de error en el
     * contexto y devuelve null (el llamante debe comprobarlo y hacer return).
     */
    private static Cuenta validarCuentaYCantidad(Context ctx, MovimientoRequest req, BancoRepository repositorio) {
        ctx.attribute(ATTR_CLIENT_ID, req.getId());

        if (req.getId() == null || req.getId().isBlank()) {
            ctx.status(HttpStatus.BAD_REQUEST);
            ctx.json(Map.of("error", "El campo 'id' es obligatorio"));
            return null;
        }
        if (req.getCantidad() == null || req.getCantidad().compareTo(BigDecimal.ZERO) <= 0) {
            ctx.status(HttpStatus.BAD_REQUEST);
            ctx.json(Map.of("error", "El campo 'cantidad' debe ser un número positivo"));
            return null;
        }

        Cuenta cuenta = repositorio.obtener(req.getId());
        if (cuenta == null) {
            ctx.status(HttpStatus.NOT_FOUND);
            ctx.json(Map.of("error", "Cliente no encontrado", "id", req.getId()));
            return null;
        }
        return cuenta;
    }

    private static Map<String, Object> respuestaSaldo(Cuenta cuenta) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("id", cuenta.getId());
        body.put("saldo", cuenta.getSaldo());
        return body;
    }

    private static int leerEnteroEntorno(String nombre, int porDefecto) {
        String valor = System.getenv(nombre);
        if (valor == null || valor.isBlank()) {
            return porDefecto;
        }
        try {
            int numero = Integer.parseInt(valor.strip());
            if (numero <= 0) {
                throw new NumberFormatException();
            }
            return numero;
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException("La variable de entorno " + nombre
                    + " debe ser un entero positivo, no '" + valor + "'");
        }
    }

    // ---------------------------------------------------------------------
    // Middleware de logging (app.after)
    // ---------------------------------------------------------------------

    /**
     * Ejecutado tras CADA petición (éxito o error). Calcula el tiempo de ejecución,
     * extrae el id de cliente y encola la línea en el formato estricto exigido:
     * TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE
     * El timestamp es el fin de la petición y TIEMPO_MS lleva decimales (resolución de
     * microsegundos), porque casi todas las peticiones duran menos de 1 ms.
     */
    private static void registrarTrafico(Context ctx, TrafficLogger trafficLogger) {
        Long inicio = ctx.attribute(ATTR_START_TIME);
        double tiempoMs = (inicio != null) ? (System.nanoTime() - inicio) / 1_000_000.0 : -1;

        String linea = TrafficLogger.formatear(Instant.now(), ctx.method().toString(), ctx.path(),
                ctx.status().getCode(), tiempoMs, extraerIdCliente(ctx));

        trafficLogger.log(linea);
    }

    /**
     * Estrategia de extracción del ID de cliente para el log, en orden de prioridad:
     *   1. Atributo dejado explícitamente por el handler de la ruta (caso normal).
     *   2. Path param "id" (rutas GET, por si el handler no llegó a ejecutarse).
     *   3. Campo "id" del cuerpo JSON (rutas POST, por si el handler no llegó a ejecutarse
     *      o el bodyAsClass() falló antes de poder fijar el atributo).
     *   4. "UNKNOWN" si nada de lo anterior es posible (p.ej. ruta inexistente -> 404 genérico).
     */
    private static String extraerIdCliente(Context ctx) {
        String idAtributo = ctx.attribute(ATTR_CLIENT_ID);
        if (idAtributo != null && !idAtributo.isBlank()) {
            return idAtributo;
        }

        try {
            String idPath = ctx.pathParam("id");
            if (idPath != null && !idPath.isBlank()) {
                return idPath;
            }
        } catch (Exception ignored) {
            // La ruta actual no define un path param "id"
        }

        try {
            String body = ctx.body();
            if (body != null && !body.isBlank()) {
                JsonNode node = MAPPER.readTree(body);
                if (node != null && node.has("id") && !node.get("id").isNull()) {
                    return node.get("id").asText();
                }
            }
        } catch (Exception ignored) {
            // Cuerpo ausente, no es JSON válido, o no tiene campo "id"
        }

        return "UNKNOWN";
    }
}
