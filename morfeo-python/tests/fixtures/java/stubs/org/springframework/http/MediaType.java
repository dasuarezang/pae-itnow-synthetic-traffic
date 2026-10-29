package org.springframework.http;
/** Stub de pruebas: solo las constantes que usan los fixtures. */
public class MediaType {
  public static final MediaType APPLICATION_JSON = new MediaType();
  public static final MediaType APPLICATION_XML = new MediaType();
  public static MediaType valueOf(String value) { return new MediaType(); }
}
