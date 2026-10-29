package io.micronaut.http.client.annotation;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target(ElementType.TYPE) @Retention(RetentionPolicy.RUNTIME) public @interface Client { String value() default ""; }
