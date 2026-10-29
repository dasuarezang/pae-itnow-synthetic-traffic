package com.example.j1;
import jakarta.ws.rs.*;
// a method-level @Path on a class whose own @Path is "/"
@Path("/")
public class Health {
  @GET @Path("health") public String health() { return "ok"; }
  @GET public String root() { return "root"; }
}
