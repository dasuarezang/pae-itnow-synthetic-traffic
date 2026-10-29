package com.example.rs;
import jakarta.ws.rs.*;
import jakarta.ws.rs.core.Context;
import jakarta.ws.rs.core.UriInfo;
import java.util.List;
@Path("/products")
@Produces("application/json")
public class ProductResource {
    @GET public List<Product> list(@QueryParam("q") String q, @DefaultValue("20") @QueryParam("size") int size, @Context UriInfo uri) { return List.of(); }
    @GET @Path("{ id : \\d+ }") public Product one(@PathParam("id") long id, @HeaderParam("X-Tenant") String tenant) { return null; }
    @POST @Consumes("application/json") public Product create(Product p) { return p; }
    @DELETE @Path("/{id}") public void delete(@PathParam("id") long id, @CookieParam("session") String s) { }
    @PURGE @Path("/cache") public void purge() { }
    @Path("/{id}/reviews") public ReviewsResource reviews(@PathParam("id") long id) { return new ReviewsResource(); }
}
