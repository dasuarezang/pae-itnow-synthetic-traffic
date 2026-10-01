package com.example.bankapi;

import com.example.bankapi.logging.TrafficLogger;
import com.example.bankapi.repository.BancoRepository;
import io.javalin.Javalin;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.math.BigDecimal;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.regex.Pattern;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Levanta la aplicación real en un puerto libre, le hace peticiones HTTP y comprueba
 * las respuestas y el trafico.log resultante.
 */
class ApiTest {

    // Formato que espera el log_analyzer de MORFEO (formato "pipe")
    private static final Pattern LINEA_LOG = Pattern.compile(
            "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}\\.\\d{6}Z \\| [A-Z]+ \\| [^|]+ \\| \\d{3} \\| \\d+\\.\\d{3} \\| [^|]+$");

    @TempDir
    Path tmp;

    private Path ficheroLog;
    private BancoRepository repositorio;
    private TrafficLogger logger;
    private Javalin app;
    private HttpClient http;
    private String base;

    @BeforeEach
    void arrancar() {
        ficheroLog = tmp.resolve("trafico.log");
        repositorio = new BancoRepository();
        repositorio.precargarDatos();
        logger = new TrafficLogger(ficheroLog);
        app = Main.crearApp(repositorio, logger, 64).start(0);
        http = HttpClient.newHttpClient();
        base = "http://localhost:" + app.port();
    }

    @AfterEach
    void parar() {
        app.stop();
        logger.shutdown();
    }

    private HttpResponse<String> get(String ruta) throws Exception {
        return http.send(HttpRequest.newBuilder(URI.create(base + ruta)).GET().build(),
                HttpResponse.BodyHandlers.ofString());
    }

    private HttpRequest post(String ruta, String json) {
        return HttpRequest.newBuilder(URI.create(base + ruta))
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(json))
                .build();
    }

    private HttpResponse<String> enviar(String ruta, String json) throws Exception {
        return http.send(post(ruta, json), HttpResponse.BodyHandlers.ofString());
    }

    /** Para la app y el logger para que todas las líneas estén en el fichero. */
    private List<String> lineasDelLog() throws Exception {
        app.stop();
        logger.shutdown();
        return Files.readAllLines(ficheroLog, StandardCharsets.UTF_8);
    }

    @Test
    void endpointsBasicos() throws Exception {
        assertEquals(200, get("/api/saldo/user_001").statusCode());
        assertEquals(404, get("/api/saldo/nadie").statusCode());
        assertEquals(200, enviar("/api/ingreso", "{\"id\":\"user_001\",\"cantidad\":100.50}").statusCode());
        assertEquals(200, enviar("/api/retirada", "{\"id\":\"user_001\",\"cantidad\":50}").statusCode());
        assertEquals(400, enviar("/api/retirada", "{\"id\":\"user_002\",\"cantidad\":999999}").statusCode());
        assertEquals(201, enviar("/api/usuario/crear", "{\"id\":\"user_004\",\"saldo_inicial\":300}").statusCode());
        assertEquals(409, enviar("/api/usuario/crear", "{\"id\":\"user_004\",\"saldo_inicial\":300}").statusCode());

        assertEquals(0, repositorio.obtener("user_001").getSaldo().compareTo(new BigDecimal("1050.50")));
    }

    @Test
    void cuerposInvalidosSon400YNo500() throws Exception {
        assertEquals(400, enviar("/api/ingreso", "{esto no es json").statusCode());
        assertEquals(400, enviar("/api/ingreso", "").statusCode());
        assertEquals(400, enviar("/api/ingreso", "null").statusCode());
        assertEquals(400, enviar("/api/ingreso", "{\"id\":\"user_001\",\"cantidad\":\"mucho\"}").statusCode());
        assertEquals(400, enviar("/api/retirada", "{\"id\":\"user_001\",\"cantidad\":-5}").statusCode());
        assertEquals(400, enviar("/api/usuario/crear", "null").statusCode());

        HttpResponse<String> r = enviar("/api/ingreso", "{esto no es json");
        assertTrue(!r.body().contains("Unexpected character"), "no debe filtrar el detalle interno: " + r.body());
    }

    @Test
    void cadaPeticionDejaUnaLineaConElFormatoDelContrato() throws Exception {
        get("/api/saldo/user_001");
        enviar("/api/ingreso", "{\"id\":\"user_002\",\"cantidad\":1}");
        enviar("/api/ingreso", "{esto no es json");
        get("/ruta/que/no/existe");
        // Intento de inyección en el log a través del id
        enviar("/api/ingreso", "{\"id\":\"x|y\\n2026-01-01T00:00:00.000000Z | GET | /falso | 200 | 1.000 | z\",\"cantidad\":1}");

        List<String> lineas = lineasDelLog();
        assertEquals(5, lineas.size(), String.join("\n", lineas));
        for (String linea : lineas) {
            assertTrue(LINEA_LOG.matcher(linea).matches(), "línea fuera de formato: " + linea);
        }
        assertTrue(lineas.get(0).contains("| GET | /api/saldo/user_001 | 200 |"), lineas.get(0));
        assertTrue(lineas.get(0).endsWith("| user_001"), lineas.get(0));
        assertTrue(lineas.get(2).contains("| POST | /api/ingreso | 400 |"), lineas.get(2));
        assertTrue(lineas.get(3).contains("| 404 |") && lineas.get(3).endsWith("| UNKNOWN"), lineas.get(3));
        assertTrue(lineas.get(4).contains("| 404 |") && lineas.get(4).endsWith("| x_y_2026-01-01T00:00:00.000000Z _ GET _ /falso _ 200 _ 1.000 _ z"),
                lineas.get(4));
    }

    @Test
    void retiradasConcurrentesPorHttp() throws Exception {
        // user_002 tiene 500 €: de 1.000 retiradas de 1 € solo pueden salir 500.
        // 32 clientes a la vez: abrir 1.000 conexiones de golpe satura la cola de
        // conexiones del sistema operativo y el fallo sería del test, no del servidor.
        ExecutorService clientes = Executors.newFixedThreadPool(32);
        List<Future<Integer>> respuestas = new ArrayList<>();
        for (int i = 0; i < 1_000; i++) {
            respuestas.add(clientes.submit(() -> enviar("/api/retirada", "{\"id\":\"user_002\",\"cantidad\":1}").statusCode()));
        }
        List<Integer> estados = new ArrayList<>();
        for (Future<Integer> r : respuestas) {
            estados.add(r.get());
        }
        clientes.shutdown();
        long ok = estados.stream().filter(s -> s == 200).count();
        long sinFondos = estados.stream().filter(s -> s == 400).count();

        assertEquals(500, ok);
        assertEquals(500, sinFondos);
        assertEquals(0, repositorio.obtener("user_002").getSaldo().compareTo(BigDecimal.ZERO));
        assertEquals(1_000, lineasDelLog().size());
    }
}
