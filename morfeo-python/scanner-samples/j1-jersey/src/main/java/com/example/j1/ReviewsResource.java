package com.example.j1;
import jakarta.ws.rs.*;
import java.util.List;
// reached only through ProductResource#reviews (no class @Path)
public class ReviewsResource {
  public record Review(int stars, String text) { }
  @GET public List<Review> list() { return List.of(); }
  @POST public void add(Review r) { }
  @GET @Path("/{reviewId}") public Review one(@PathParam("reviewId") String reviewId) { return null; }
}
