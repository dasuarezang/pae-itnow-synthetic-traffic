package org.springframework.web.servlet.function;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public interface RequestPredicate {
  default RequestPredicate and(RequestPredicate other) { return this; }
  default RequestPredicate or(RequestPredicate other) { return this; }
}
