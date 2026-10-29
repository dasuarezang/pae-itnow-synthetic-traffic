package io.micronaut.http.annotation;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target(ElementType.PARAMETER) @Retention(RetentionPolicy.RUNTIME) public @interface CookieValue { String value() default ""; String name() default ""; }
