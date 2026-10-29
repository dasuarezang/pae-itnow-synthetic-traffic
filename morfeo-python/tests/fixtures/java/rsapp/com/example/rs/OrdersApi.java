package com.example.rs;
import jakarta.ws.rs.*;
/** Anotaciones en la interfaz, como las genera openapi-generator. */
@Path("/orders")
public interface OrdersApi {
    @POST @Consumes("application/x-www-form-urlencoded") String create(@FormParam("product") String product, @FormParam("units") int units);
    @GET @Path("/search") String search(@BeanParam Filter filter);
    class Filter {
        @QueryParam("status") public String status;
        @HeaderParam("X-Trace") public String trace;
    }
}
