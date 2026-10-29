package com.example.q1;
import jakarta.ws.rs.*;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
// a REST CLIENT: calls another service. Its @GET is an outgoing call, not an endpoint of this app.
@RegisterRestClient(configKey = "fx")
@Path("/rates")
public interface FxClient {
  @GET @Path("/{currency}") String rate(@PathParam("currency") String currency);
}
