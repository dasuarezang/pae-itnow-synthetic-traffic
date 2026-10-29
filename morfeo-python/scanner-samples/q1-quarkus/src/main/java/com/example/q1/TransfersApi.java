package com.example.q1;
import jakarta.ws.rs.*;
// interface with the annotations, implemented below
@Path("/transfers")
public interface TransfersApi {
  record Transfer(String from, String to, long cents) { }
  @POST String create(Transfer t);
  @GET @Path("/{id}") String get(@PathParam("id") String id);
}
