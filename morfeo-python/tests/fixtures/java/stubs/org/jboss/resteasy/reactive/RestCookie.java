package org.jboss.resteasy.reactive;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target(ElementType.PARAMETER) @Retention(RetentionPolicy.RUNTIME) public @interface RestCookie { String value() default ""; }
