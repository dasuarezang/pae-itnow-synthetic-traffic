package org.springframework.web.servlet.function;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public abstract class RequestPredicates {
  public static RequestPredicate GET(String pattern) { return null; }
  public static RequestPredicate HEAD(String pattern) { return null; }
  public static RequestPredicate POST(String pattern) { return null; }
  public static RequestPredicate PUT(String pattern) { return null; }
  public static RequestPredicate PATCH(String pattern) { return null; }
  public static RequestPredicate DELETE(String pattern) { return null; }
  public static RequestPredicate OPTIONS(String pattern) { return null; }
  public static RequestPredicate path(String pattern) { return null; }
  public static RequestPredicate accept(org.springframework.http.MediaType... mediaTypes) { return null; }
  public static RequestPredicate param(String name, String value) { return null; }
  public static RequestPredicate method(org.springframework.http.HttpMethod httpMethod) { return null; }
  public static RequestPredicate all() { return null; }
}
