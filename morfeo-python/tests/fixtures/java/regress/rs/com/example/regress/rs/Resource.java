package com.example.regress.rs;

import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import jakarta.ws.rs.QueryParam;
import java.io.InputStream;
import org.eclipse.microprofile.openapi.annotations.parameters.RequestBody;
import org.glassfish.jersey.media.multipart.FormDataParam;

/** Jakarta REST: casos de las revisiones de analyzer-spring. */
@Path("/res")
public class Resource {
    /** Un cuerpo con una anotación de documentación. */
    @POST @Path("/mp")
    public String create(@RequestBody(description = "nuevo") Dto dto) { return "ok"; }

    /** Sobrecargas con la misma aridad. */
    @GET @Path("/a/{id}")
    public String get(@PathParam("id") String id) { return id; }

    @GET @Path("/b/{n}")
    public String get(@PathParam("n") Long n) { return String.valueOf(n); }

    @GET @Path("/o")
    public String over(@QueryParam("o") Object o) { return "o"; }

    @GET @Path("/s")
    public String over(@QueryParam("s") String s) { return s; }

    /** Parámetros array. */
    @POST @Path("/bytes")
    public String bytes(byte[] data) { return "ok"; }

    @GET @Path("/tags")
    public String tags(@QueryParam("tag") String[] tag) { return "ok"; }

    /** Subida de un fichero con Jersey multipart: partes de formulario, no cuerpo JSON. */
    @POST @Path("/up")
    public String upload(@FormDataParam("file") InputStream file, @FormDataParam("name") String name) { return name; }
}
