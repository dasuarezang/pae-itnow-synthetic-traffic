package com.example.regress.fn2;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.context.annotation.Bean;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Un @Bean que monta otro @Bean: Spring registra los dos. */
public class Beans {
    @Bean public RouterFunction<ServerResponse> people() { return route(GET("/people"), this::h); }
    @Bean public RouterFunction<ServerResponse> v1() { return nest(path("/v1"), people()); }

    ServerResponse h(ServerRequest r) { return null; }
}
