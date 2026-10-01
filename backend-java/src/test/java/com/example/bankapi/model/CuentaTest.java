package com.example.bankapi.model;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class CuentaTest {

    @Test
    void retirarNoDejaElSaldoEnNegativo() {
        Cuenta cuenta = new Cuenta("c", new BigDecimal("10.00"));
        assertFalse(cuenta.retirar(new BigDecimal("10.01")));
        assertTrue(cuenta.retirar(new BigDecimal("10.00")));
        assertEquals(0, cuenta.getSaldo().compareTo(BigDecimal.ZERO));
    }

    @Test
    void retiradasConcurrentesSobreLaMismaCuentaSonAtomicas() throws Exception {
        // 500 € y 2.000 retiradas de 1 € lanzadas a la vez: deben salir exactamente 500.
        Cuenta cuenta = new Cuenta("c", new BigDecimal("500.00"));
        int intentos = 2_000;
        ExecutorService pool = Executors.newFixedThreadPool(64);
        CountDownLatch salida = new CountDownLatch(1);
        AtomicInteger exitos = new AtomicInteger();

        for (int i = 0; i < intentos; i++) {
            pool.submit(() -> {
                salida.await();
                if (cuenta.retirar(BigDecimal.ONE)) {
                    exitos.incrementAndGet();
                }
                return null;
            });
        }
        salida.countDown();
        pool.shutdown();
        assertTrue(pool.awaitTermination(30, TimeUnit.SECONDS));

        assertEquals(500, exitos.get());
        assertEquals(0, cuenta.getSaldo().compareTo(BigDecimal.ZERO));
    }

    @Test
    void ingresosYRetiradasConcurrentesCuadran() throws Exception {
        Cuenta cuenta = new Cuenta("c", new BigDecimal("1000.00"));
        ExecutorService pool = Executors.newFixedThreadPool(32);
        for (int i = 0; i < 1_000; i++) {
            pool.submit(() -> cuenta.ingresar(new BigDecimal("0.10")));
            pool.submit(() -> cuenta.retirar(new BigDecimal("0.10")));
        }
        pool.shutdown();
        assertTrue(pool.awaitTermination(30, TimeUnit.SECONDS));

        // Como el saldo nunca baja de 900, ninguna retirada falla y el total vuelve a 1000
        assertEquals(0, cuenta.getSaldo().compareTo(new BigDecimal("1000.00")));
    }
}
