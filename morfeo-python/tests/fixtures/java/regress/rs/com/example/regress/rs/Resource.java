package com.example.regress.rs;

import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import org.eclipse.microprofile.openapi.annotations.parameters.RequestBody;

/** Jakarta REST: cuerpo con una anotación de documentación y sobrecargas con la misma aridad. */
@Path("/res")
public class Resource {
    @POST @Path("/mp")
    public String create(@RequestBody(description = "nuevo") Dto dto) { return "ok"; }

    @GET @Path("/a/{id}")
    public String get(@PathParam("id") String id) { return id; }

    @GET @Path("/b/{n}")
    public String get(@PathParam("n") Long n) { return String.valueOf(n); }
}
