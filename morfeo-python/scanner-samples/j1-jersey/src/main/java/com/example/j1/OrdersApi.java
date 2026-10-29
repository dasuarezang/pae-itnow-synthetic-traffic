package com.example.j1;
import jakarta.ws.rs.*;
import jakarta.ws.rs.core.MediaType;
// annotations on an interface (as openapi-generator writes them for JAX-RS)
@Path("/orders")
public interface OrdersApi {
  record OrderForm(String product, int units) { }
  @POST @Consumes(MediaType.APPLICATION_FORM_URLENCODED) String create(@FormParam("product") String product, @FormParam("units") int units);
  @GET @Path("/{orderId}") String get(@PathParam("orderId") String orderId);
  @GET @Path("/search") String search(@BeanParam Filter filter);
  class Filter {
    @QueryParam("status") public String status;
    @QueryParam("from") public String from;
    @HeaderParam("X-Trace") public String trace;
  }
}
