package org.springframework.web.reactive.function.server;
/** Stub de pruebas: solo las firmas que usa el escáner. */
@FunctionalInterface public interface HandlerFunction<T extends ServerResponse> { T handle(ServerRequest request) throws Exception; }
