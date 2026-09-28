package com.example.bankapi.model;

import java.math.BigDecimal;

/**
 * Representa la cuenta de un cliente en memoria.
 *
 * Thread-safety: cada instancia de Cuenta actúa como su propio monitor. Las operaciones
 * de ingreso y, sobre todo, de retirada (que combinan "leer saldo + comprobar + escribir
 * saldo" en una sola sección crítica) son atómicas gracias a los métodos "synchronized".
 * Esto es exactamente lo que se necesita cuando JMeter lanza miles de peticiones
 * concurrentes contra la MISMA cuenta: solo un hilo puede ejecutar retirar()/ingresar()
 * sobre esa cuenta en cada instante, evitando así condiciones de carrera (race conditions)
 * que podrían dejar el saldo en un estado inconsistente o permitir retiradas por encima
 * del saldo disponible.
 *
 * Nótese que la sincronización es por-cuenta (no un lock global), por lo que peticiones
 * concurrentes sobre CUENTAS DISTINTAS no se bloquean entre sí.
 */
public class Cuenta {

    private final String id;
    private BigDecimal saldo;

    public Cuenta(String id, BigDecimal saldoInicial) {
        this.id = id;
        this.saldo = saldoInicial;
    }

    public String getId() {
        return id;
    }

    /**
     * Lectura sincronizada del saldo. Garantiza visibilidad entre hilos del último
     * valor escrito (happens-before), no solo atomicidad.
     */
    public synchronized BigDecimal getSaldo() {
        return saldo;
    }

    /**
     * Ingreso de fondos. Operación atómica: no puede intercalarse con otro ingreso
     * o retirada sobre la misma cuenta.
     */
    public synchronized void ingresar(BigDecimal cantidad) {
        this.saldo = this.saldo.add(cantidad);
    }

    /**
     * Retirada de fondos. La comprobación de saldo suficiente y el descuento posterior
     * se ejecutan de forma atómica (una única sección crítica), por lo que dos hilos
     * jamás pueden "ver" el mismo saldo disponible y descontar ambos sin control.
     *
     * @param cantidad importe a retirar (se asume > 0, validado antes de llamar a este método)
     * @return true si la operación se realizó con éxito, false si no había fondos suficientes
     */
    public synchronized boolean retirar(BigDecimal cantidad) {
        if (this.saldo.compareTo(cantidad) < 0) {
            return false;
        }
        this.saldo = this.saldo.subtract(cantidad);
        return true;
    }
}
