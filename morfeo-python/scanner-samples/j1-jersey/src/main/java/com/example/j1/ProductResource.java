package com.example.j1;
import jakarta.ws.rs.*;
import jakarta.ws.rs.core.*;
import java.util.List;
// class @Path, every HTTP method, regex variable, query/header/cookie params, @DefaultValue, @Context ignored, locator
@Path("/products")
@Produces(MediaType.APPLICATION_JSON)
public class ProductResource {
  @GET public List<Product> list(@QueryParam("q") String q, @DefaultValue("20") @QueryParam("size") int size, @Context UriInfo uri) { return List.of(); }
  @GET @Path("{id: \\d+}") public Product one(@PathParam("id") long id, @HeaderParam("X-Tenant") String tenant) { return null; }
  @POST @Consumes(MediaType.APPLICATION_JSON) public Response create(Product p) { return Response.ok().build(); }
  @PUT @Path("/{id}") public Product put(@PathParam("id") long id, Product p) { return p; }
  @DELETE @Path("/{id}") public void delete(@PathParam("id") long id, @CookieParam("session") String s) { }
  @PATCH @Path("/{id}") public Product patch(@PathParam("id") long id, Product p) { return p; }
  @HEAD @Path("/{id}") public Response head(@PathParam("id") long id) { return Response.ok().build(); }
  // sub-resource locator: no HTTP method, returns the resource that handles the rest of the path
  @Path("/{id}/reviews") public ReviewsResource reviews(@PathParam("id") long id) { return new ReviewsResource(); }
}
