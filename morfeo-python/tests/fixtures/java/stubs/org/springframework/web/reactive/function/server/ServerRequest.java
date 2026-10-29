package org.springframework.web.reactive.function.server;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public interface ServerRequest {
  String pathVariable(String name);
  java.util.Optional<String> queryParam(String name);
  <T> Object bodyToMono(Class<? extends T> elementClass);
}
