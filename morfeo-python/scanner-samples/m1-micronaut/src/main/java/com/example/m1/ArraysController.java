package com.example.m1;
import io.micronaut.http.annotation.*;
// an array parameter: a repeated query value
@Controller("/arrays")
public class ArraysController {
  @Get("/tags") public String tags(@QueryValue String[] tag) { return "ok"; }
}
