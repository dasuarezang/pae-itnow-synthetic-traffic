package io.micronaut.http.annotation;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target(ElementType.PARAMETER) @Retention(RetentionPolicy.RUNTIME) public @interface Part { String value() default ""; String name() default ""; }
