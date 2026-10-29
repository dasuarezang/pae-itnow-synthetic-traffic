package org.eclipse.microprofile.rest.client.inject;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target(ElementType.TYPE) @Retention(RetentionPolicy.RUNTIME) public @interface RegisterRestClient { String configKey() default ""; }
