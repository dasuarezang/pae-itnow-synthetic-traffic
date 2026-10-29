package com.example.regress.fn3;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.accept;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.context.annotation.Bean;
import org.springframework.http.MediaType;
import org.springframework.web.servlet.function.RequestPredicate;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

/** Predicados guardados en variables y textos que salen de un array. */
public class Locals {
    @Bean public RouterFunction<ServerResponse> stored() {
        RequestPredicate api = path("/api");
        RouterFunction<ServerResponse> health = route(GET("/health"), r -> null);
        return health.and(nest(api, route(GET("/lx"), r -> null)));
    }

    @Bean public RouterFunction<ServerResponse> storedOr() {
        RequestPredicate json = accept(MediaType.APPLICATION_JSON);
        return route(GET("/la"), r -> null).andNest(path("/lb"), route(GET("/lc").or(json), r -> null));
    }

    @Bean public RouterFunction<ServerResponse> fromArray(String[] ps) {
        return route().GET("/items", accept(MediaType.valueOf(ps[0].trim())), r -> null).build();
    }
}
