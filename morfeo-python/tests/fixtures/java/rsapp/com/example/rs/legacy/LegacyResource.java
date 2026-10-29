package com.example.rs.legacy;
import javax.ws.rs.*;
/** javax.ws.rs (Java EE 8, Dropwizard 2): mismas reglas. */
@Path("/legacy")
public class LegacyResource {
    @GET @Path("/{id}") public String get(@PathParam("id") String id) { return id; }
}
