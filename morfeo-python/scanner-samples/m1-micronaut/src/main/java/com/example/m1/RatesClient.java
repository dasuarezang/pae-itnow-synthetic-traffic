package com.example.m1;
import io.micronaut.http.annotation.*;
import io.micronaut.http.client.annotation.Client;
// a declarative HTTP CLIENT: its @Get is an outgoing call, not an endpoint of this app
@Client("https://rates.example.com")
public interface RatesClient {
  @Get("/rates/{currency}") String rate(String currency);
}
