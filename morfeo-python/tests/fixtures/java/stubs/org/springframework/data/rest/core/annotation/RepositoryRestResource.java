package org.springframework.data.rest.core.annotation;
import java.lang.annotation.*;
/** Stub de pruebas: solo las firmas que usa el escáner. */
@Target(ElementType.TYPE) @Retention(RetentionPolicy.RUNTIME) public @interface RepositoryRestResource {
  boolean exported() default true;
  String path() default "";
  String collectionResourceRel() default "";
}
