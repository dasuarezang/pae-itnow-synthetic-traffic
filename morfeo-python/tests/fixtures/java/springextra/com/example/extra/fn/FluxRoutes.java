package com.example.extra.fn;

import static org.springframework.web.reactive.function.server.RequestPredicates.DELETE;
import static org.springframework.web.reactive.function.server.RouterFunctions.route;

import org.springframework.web.reactive.function.server.RouterFunction;
import org.springframework.web.reactive.function.server.ServerRequest;
import org.springframework.web.reactive.function.server.ServerResponse;

/** Rutas funcionales de WebFlux. */
public class FluxRoutes {
    public record Order(String product, int units) { }

    public RouterFunction<ServerResponse> orders() {
        return route().PUT("/rx/orders/{id}", this::update).build().andRoute(DELETE("/rx/orders/{id}"), this::update);
    }

    ServerResponse update(ServerRequest r) {
        r.pathVariable("id");
        r.queryParam("format");
        r.bodyToMono(Order.class);
        return null;
    }
}
