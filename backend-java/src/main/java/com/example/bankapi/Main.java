package com.example.bankapi;

import com.example.bankapi.dto.CrearUsuarioRequest;
import com.example.bankapi.dto.MovimientoRequest;
import com.example.bankapi.logging.TrafficLogger;
import com.example.bankapi.model.Cuenta;
import com.example.bankapi.repository.BancoRepository;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.javalin.Javalin;
import io.javalin.http.Context;
import io.javalin.http.HttpStatus;

import java.math.BigDecimal;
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
 */
public class Main {

    // Claves usadas para pasar datos entre el handler de la ruta y el middleware "after"
    private static final String ATTR_START_TIME = "startTime";
    private static final String ATTR_CLIENT_ID = "clientId";

    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final BancoRepository repositorio = new BancoRepository();
    private static final TrafficLogger trafficLogger = new TrafficLogger();

    public static void main(String[] args) {

        // 1. Precarga de los 3 clientes ficticios exigidos
        repositorio.precargarDatos();

        // 2. Arranque de Javalin
        Javalin app = Javalin.create(config -> config.showJavalinBanner = false);

        // 3. Middleware GLOBAL "before": se ejecuta antes de CUALQUIER ruta.
        //    Guardamos el instante de inicio (en nanosegundos, para máxima precisión)
        //    como atributo del contexto de la petición.
        app.before(ctx -> ctx.attribute(ATTR_START_TIME, System.nanoTime()));

        // 4. Definición de endpoints
        registrarRutas(app);

        // 5. Middleware GLOBAL "after": se ejecuta tras CUALQUIER petición, tanto si
        //    terminó en éxito como si terminó en error (400/404/500...). Es aquí donde
        //    se calcula la duración y se escribe la línea en trafico.log.
        app.after(Main::registrarTrafico);

        // 6. Manejo uniforme de excepciones (p.ej. JSON mal formado en el body) -> 400.
        //    Nota: app.after() se ejecuta igualmente aunque el handler lance una excepción,
        //    por lo que la petición queda registrada en el log también en este caso.
        app.exception(Exception.class, (e, ctx) -> {
            ctx.status(HttpStatus.BAD_REQUEST);
            ctx.json(Map.of("error", "Petición inválida: " + e.getMessage()));
        });

        // 7. Apagado ordenado del logger asíncrono al detener la aplicación
        Runtime.getRuntime().addShutdownHook(new Thread(trafficLogger::shutdown));

        app.start(7070);
    }

    // ---------------------------------------------------------------------
    // Rutas
    // ---------------------------------------------------------------------

    private static void registrarRutas(Javalin app) {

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
            ctx.attribute(ATTR_CLIENT_ID, req.getId());

            Cuenta cuenta = validarCuentaYCantidad(ctx, req);
            if (cuenta == null) return; // la respuesta de error ya se ha escrito

            cuenta.ingresar(req.getCantidad());
            ctx.status(HttpStatus.OK);
            ctx.json(respuestaSaldo(cuenta));
        });

        // POST /api/retirada -> {"id": "...", "cantidad": X}. 400 si no hay fondos.
        app.post("/api/retirada", ctx -> {
            MovimientoRequest req = ctx.bodyAsClass(MovimientoRequest.class);
            ctx.attribute(ATTR_CLIENT_ID, req.getId());

            Cuenta cuenta = validarCuentaYCantidad(ctx, req);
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
    private static Cuenta validarCuentaYCantidad(Context ctx, MovimientoRequest req) {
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

    // ---------------------------------------------------------------------
    // Middleware de logging (app.after)
    // ---------------------------------------------------------------------

    /**
     * Ejecutado tras CADA petición (éxito o error). Calcula el tiempo de ejecución,
     * extrae el id de cliente y encola la línea en el formato estricto exigido:
     * TIMESTAMP_ISO8601 | METODO_HTTP | ENDPOINT | STATUS_CODE | TIEMPO_MS | ID_CLIENTE
     */
    private static void registrarTrafico(Context ctx) {
        Long inicio = ctx.attribute(ATTR_START_TIME);
        long tiempoMs = (inicio != null) ? (System.nanoTime() - inicio) / 1_000_000 : -1;

        String metodo = ctx.method().toString();
        String endpoint = ctx.path();
        int status = ctx.status().getCode();
        String idCliente = extraerIdCliente(ctx);

        String linea = String.format("%s | %s | %s | %d | %d | %s",
                Instant.now().toString(), metodo, endpoint, status, tiempoMs, idCliente);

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
                if (node.has("id") && !node.get("id").isNull()) {
                    return node.get("id").asText();
                }
            }
        } catch (Exception ignored) {
            // Cuerpo ausente, no es JSON válido, o no tiene campo "id"
        }

        return "UNKNOWN";
    }
}
