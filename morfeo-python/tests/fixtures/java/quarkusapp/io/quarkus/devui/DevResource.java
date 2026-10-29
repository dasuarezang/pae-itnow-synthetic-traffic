package io.quarkus.devui;
import jakarta.ws.rs.*;
/** Recurso del propio framework dentro del uber-jar: no es de la aplicación. */
@Path("/q/dev")
public class DevResource {
    @GET public String ui() { return ""; }
}
