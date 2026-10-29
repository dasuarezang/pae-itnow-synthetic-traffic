package com.example.mn;
import io.micronaut.http.annotation.*;
import io.micronaut.http.client.annotation.Client;
/** Cliente HTTP declarativo: no es un endpoint de esta aplicación. */
@Client("https://rates.example.com")
public interface RatesClient {
    @Get("/rates/{currency}") String rate(String currency);
}
