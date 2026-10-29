package org.springframework.web.servlet.function;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public interface RouterFunction<T extends ServerResponse> {
  default RouterFunction<T> andRoute(RequestPredicate predicate, HandlerFunction<T> handler) { return this; }
  default RouterFunction<T> and(RouterFunction<T> other) { return this; }
  default RouterFunction<T> andNest(RequestPredicate predicate, RouterFunction<T> routerFunction) { return this; }
}
