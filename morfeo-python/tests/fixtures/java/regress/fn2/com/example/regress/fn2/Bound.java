package com.example.regress.fn2;

import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Handler recibido como parámetro: h::hello compila un Objects.requireNonNull(h) entre la ruta y la llamada. */
public class Bound {
    public static class Handler {
        public ServerResponse hello(ServerRequest r) { return null; }
    }

    public RouterFunction<ServerResponse> bound(Handler h) {
        return route()
                .path("/grp", b -> b.GET("/{id}", h::hello).GET("", h::hello))
                .GET("/bound", h::hello)
                .build();
    }
}
