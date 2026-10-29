package jakarta.ws.rs;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target({ElementType.TYPE, ElementType.METHOD}) @Retention(RetentionPolicy.RUNTIME) public @interface Consumes { String[] value() default "*/*"; }
