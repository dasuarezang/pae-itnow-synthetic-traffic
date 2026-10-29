package com.example.j1;
import jakarta.ws.rs.*;
// array parameters: a raw byte[] body and a repeated query parameter
@Path("/arrays")
public class Arrays {
  @POST @Path("bytes") @Consumes("application/octet-stream") public String bytes(byte[] data) { return "ok"; }
  @GET @Path("tags") public String tags(@QueryParam("tag") String[] tag) { return "ok"; }
}
