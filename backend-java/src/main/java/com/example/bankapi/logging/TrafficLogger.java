package com.example.bankapi.logging;

import java.io.BufferedWriter;
import java.io.FileWriter;
import java.io.IOException;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

/**
 * Logger de tráfico ASÍNCRONO y THREAD-SAFE hacia el fichero físico "trafico.log".
 *
 * Diseño (patrón productor-consumidor):
 *   - Cada petición HTTP actúa como PRODUCTOR: simplemente ofrece una línea de texto a
 *     una BlockingQueue. Esta operación es no bloqueante y extremadamente rápida, por lo
 *     que cientos/miles de hilos de petición de JMeter pueden invocarla concurrentemente
 *     sin apenas coste ni contención.
 *   - Un único hilo dedicado actúa como CONSUMIDOR: vacía la cola secuencialmente y
 *     escribe cada línea en trafico.log.
 *
 * Ventajas de este enfoque frente a que cada hilo HTTP escriba directamente al fichero:
 *   1. Se evita contención de I/O en disco bajo carga alta (un único escritor secuencial).
 *   2. Se evita cualquier condición de carrera sobre el fichero (solo un hilo lo abre/escribe).
 *   3. La latencia de las peticiones HTTP no depende de la latencia de disco.
 *   4. No depende de la consola de Docker: escribe directamente en el sistema de ficheros
 *      local, cumpliendo el requisito de trazabilidad física.
 */
public class TrafficLogger {

    private static final String LOG_FILE = "trafico.log";

    private final BlockingQueue<String> cola = new LinkedBlockingQueue<>();
    private final Thread hiloEscritor;
    private volatile boolean activo = true;

    public TrafficLogger() {
        hiloEscritor = new Thread(this::procesarCola, "traffic-log-writer");
        hiloEscritor.setDaemon(true);
        hiloEscritor.start();
    }

    /**
     * Encola una línea de log. Método no bloqueante y seguro para ser invocado
     * concurrentemente desde cualquier número de hilos de petición.
     */
    public void log(String linea) {
        cola.offer(linea);
    }

    private void procesarCola() {
        try (BufferedWriter writer = new BufferedWriter(new FileWriter(LOG_FILE, true))) {
            while (activo || !cola.isEmpty()) {
                String linea = cola.poll(500, TimeUnit.MILLISECONDS);
                if (linea != null) {
                    writer.write(linea);
                    writer.newLine();
                    writer.flush(); // flush inmediato: trazabilidad en tiempo real durante la prueba de estrés
                }
            }
        } catch (IOException e) {
            System.err.println("Error escribiendo en " + LOG_FILE + ": " + e.getMessage());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /**
     * Apagado ordenado: deja de aceptar nuevas iteraciones tras vaciar la cola pendiente.
     * Se invoca desde un shutdown hook al detener la aplicación.
     */
    public void shutdown() {
        activo = false;
        try {
            hiloEscritor.join(2000);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
    }
}
