package com.example.bankapi.repository;

import com.example.bankapi.model.Cuenta;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Repositorio en memoria (sin base de datos externa).
 *
 * Se utiliza ConcurrentHashMap para permitir que múltiples hilos lean y escriban en el
 * conjunto de cuentas de forma segura y con alto rendimiento (locking interno por segmento,
 * no un lock global), sin necesidad de sincronizar manualmente el acceso al mapa.
 *
 * La atomicidad de las OPERACIONES DE SALDO (ingreso/retirada) no depende de este mapa,
 * sino de la sincronización interna de cada objeto Cuenta (ver Cuenta.java).
 */
@Repository
public class BancoRepository {

    private final ConcurrentHashMap<String, Cuenta> cuentas = new ConcurrentHashMap<>();

    /** Arranca con los 3 clientes ficticios ya cargados. */
    public BancoRepository() {
        precargarDatos();
    }

    public Cuenta obtener(String id) {
        return cuentas.get(id);
    }

    /**
     * Crea una cuenta nueva de forma atómica usando putIfAbsent: si dos peticiones
     * concurrentes intentan crear el mismo id, solo una tendrá éxito.
     *
     * @return true si la cuenta se creó, false si el id ya existía
     */
    public boolean crear(String id, BigDecimal saldoInicial) {
        return cuentas.putIfAbsent(id, new Cuenta(id, saldoInicial)) == null;
    }

    /**
     * Precarga de clientes ficticios requerida al arrancar la aplicación.
     */
    public void precargarDatos() {
        crear("user_001", new BigDecimal("1000.00"));
        crear("user_002", new BigDecimal("500.00"));
        crear("user_003", new BigDecimal("2500.00"));
    }
}
