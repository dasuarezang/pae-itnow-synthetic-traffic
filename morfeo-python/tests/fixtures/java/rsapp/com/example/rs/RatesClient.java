package com.example.rs;
import jakarta.ws.rs.*;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
/** Cliente REST: llama a otro servicio, no es un endpoint de esta aplicación. */
@RegisterRestClient
@Path("/rates")
public interface RatesClient {
    @GET @Path("/{currency}") String rate(@PathParam("currency") String currency);
}
