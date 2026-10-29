package org.springframework.web.servlet.function;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public interface ServerRequest {
  String pathVariable(String name);
  java.util.Optional<String> param(String name);
  <T> T body(Class<T> bodyType) throws Exception;
}
