package jakarta.ws.rs;
import java.lang.annotation.*;
/** Stub de pruebas con los atributos de la anotación real. */
@Target({ElementType.PARAMETER, ElementType.FIELD, ElementType.METHOD}) @Retention(RetentionPolicy.RUNTIME) public @interface DefaultValue { String value(); }
