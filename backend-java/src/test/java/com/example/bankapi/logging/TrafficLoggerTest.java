package com.example.bankapi.logging;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.List;
import java.util.Locale;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TrafficLoggerTest {

    @TempDir
    Path tmp;

    @Test
    void formateaConSieteCamposYTimestampDeAnchoFijo() {
        String linea = TrafficLogger.formatear(Instant.parse("2026-09-28T15:10:38Z"),
                "POST", "/api/ingreso", 200, 0.4123, "user_001", "s1");
        assertEquals("2026-09-28T15:10:38.000000Z | POST | /api/ingreso | 200 | 0.412 | user_001 | s1", linea);
    }

    @Test
    void elTimestampLlevaSiempreMicrosegundos() {
        String linea = TrafficLogger.formatear(Instant.parse("2026-09-28T15:10:25.242960900Z"),
                "GET", "/x", 200, 1, "a", "s");
        assertTrue(linea.startsWith("2026-09-28T15:10:25.242960Z | "), linea);
    }

    @Test
    void usaPuntoDecimalAunqueElLocaleSeaEspanol() {
        Locale anterior = Locale.getDefault();
        Locale.setDefault(new Locale("es", "ES"));
        try {
            String linea = TrafficLogger.formatear(Instant.EPOCH, "GET", "/x", 200, 12.5, "a", "s");
            assertTrue(linea.contains("| 12.500 |"), linea);
        } finally {
            Locale.setDefault(anterior);
        }
    }

    @Test
    void saneaEndpointClienteYSesion() {
        String linea = TrafficLogger.formatear(Instant.EPOCH, "POST", "/api/a|b", 400, 1,
                "evil|id\n2026-01-01T00:00:00Z | GET | /falso | 200 | 1 | x", "s|\r\n");
        assertEquals(6, linea.chars().filter(c -> c == '|').count(), linea);
        assertTrue(linea.lines().count() == 1, linea);
    }

    @Test
    void idVacioONuloSeEscribeComoUnknown() {
        assertTrue(TrafficLogger.formatear(Instant.EPOCH, "GET", "/x", 404, 1, null, "s").endsWith("| UNKNOWN | s"));
        assertTrue(TrafficLogger.formatear(Instant.EPOCH, "GET", "/x", 404, 1, "  ", "s").endsWith("| UNKNOWN | s"));
    }

    @Test
    void elApagadoVaciaLaColaEnElFichero() throws Exception {
        Path fichero = tmp.resolve("trafico.log");
        TrafficLogger logger = new TrafficLogger(fichero);
        for (int i = 0; i < 10_000; i++) {
            logger.log("linea " + i);
        }
        logger.shutdown();

        List<String> lineas = Files.readAllLines(fichero, StandardCharsets.UTF_8);
        assertEquals(10_000, lineas.size());
        assertEquals("linea 0", lineas.get(0));
        assertEquals("linea 9999", lineas.get(9_999));
        assertEquals(0, logger.getDescartadas());
    }

    @Test
    void escribeEnUtf8() throws Exception {
        Path fichero = tmp.resolve("trafico.log");
        TrafficLogger logger = new TrafficLogger(fichero);
        logger.log("año_ñandú");
        logger.shutdown();
        assertEquals(List.of("año_ñandú"), Files.readAllLines(fichero, StandardCharsets.UTF_8));
    }

    @Test
    void conLaColaLlenaDescartaYCuenta() throws Exception {
        // Un directorio en lugar de un fichero: la escritura falla siempre y la cola se
        // llena. El logger no debe bloquear a quien llama ni crecer sin límite.
        Path directorio = Files.createDirectory(tmp.resolve("no-es-un-fichero"));
        TrafficLogger logger = new TrafficLogger(directorio, 10);
        for (int i = 0; i < 1_000; i++) {
            logger.log("linea " + i);
        }
        // El fichero nunca llega a abrirse, así que nadie saca líneas de la cola
        assertEquals(990, logger.getDescartadas());
    }
}
