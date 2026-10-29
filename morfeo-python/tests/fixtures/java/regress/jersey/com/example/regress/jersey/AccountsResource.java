package com.example.regress.jersey;

import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;

/** Spring Boot con Jersey (spring-boot-starter-jersey): sin @ApplicationPath, el prefijo sale de la configuración. */
@Path("/accounts")
public class AccountsResource {
    @GET @Path("/{id}")
    public String get(@PathParam("id") String id) { return id; }
}
