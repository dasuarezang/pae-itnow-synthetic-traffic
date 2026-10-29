package org.glassfish.jersey.media.multipart;
import java.lang.annotation.*;
/** Stub de pruebas: parte de un formulario multipart de Jersey (subida de ficheros). */
@Target(ElementType.PARAMETER) @Retention(RetentionPolicy.RUNTIME) public @interface FormDataParam { String value(); }
