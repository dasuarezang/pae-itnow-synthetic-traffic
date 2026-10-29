package com.example.rs;
import jakarta.ws.rs.*;
/** Solo se llega a través de ProductResource#reviews. */
public class ReviewsResource {
    public record Review(int stars, String text) { }
    @GET public String list() { return "[]"; }
    @POST public void add(Review r) { }
}
