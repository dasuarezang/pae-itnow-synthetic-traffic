package io.micronaut.http.annotation;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target(ElementType.METHOD) @Retention(RetentionPolicy.RUNTIME) public @interface Delete { String value() default "/"; String uri() default "/"; String[] uris() default {"/"}; String[] consumes() default {}; String[] produces() default {}; }
