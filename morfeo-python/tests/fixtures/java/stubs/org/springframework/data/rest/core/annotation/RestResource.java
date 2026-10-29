package org.springframework.data.rest.core.annotation;
import java.lang.annotation.*;
/** Stub de pruebas: solo las firmas que usa el escáner. */
@Target({ElementType.TYPE, ElementType.METHOD}) @Retention(RetentionPolicy.RUNTIME) public @interface RestResource {
  boolean exported() default true;
  String path() default "";
}
