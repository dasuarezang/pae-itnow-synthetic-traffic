package com.example.extra.fn;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.POST;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Rutas funcionales de Web MVC en los tres estilos. */
public class MvcRoutes {
    public record Limit(long cents) { }

    /** route(GET(...), h).andRoute(POST(...).and(accept(...)), h) */
    public RouterFunction<ServerResponse> hello() {
        return route(GET("/fn/hello"), this::hello).andRoute(POST("/fn/hello").and(org.springframework.web.servlet.function.RequestPredicates.accept(org.springframework.http.MediaType.APPLICATION_JSON)), this::hello);
    }

    /** Builder con path() y nest() anidados. */
    public RouterFunction<ServerResponse> accounts() {
        return route()
                .GET("/accounts", this::hello)
                .POST("/accounts", this::hello)
                .path("/accounts/{id}", b -> b
                        .GET("/movements", this::hello)
                        .nest(path("/cards"), c -> c.PUT("/{card}", this::card)))
                .build();
    }

    /** nest(path(...), route(...)) estático. */
    public RouterFunction<ServerResponse> legacy() {
        return nest(path("/legacy"), route(GET("/a"), this::hello).andRoute(POST("/b"), this::hello));
    }

    /** Ruta construida en tiempo de ejecución: no se puede leer. */
    public RouterFunction<ServerResponse> dynamic(String base) {
        return route().GET(base + "/x", this::hello).build();
    }

    ServerResponse hello(ServerRequest r) { return null; }

    ServerResponse card(ServerRequest r) throws Exception {
        String card = r.pathVariable("card");
        r.param("currency");
        Limit limit = r.body(Limit.class);
        return null;
    }
}
