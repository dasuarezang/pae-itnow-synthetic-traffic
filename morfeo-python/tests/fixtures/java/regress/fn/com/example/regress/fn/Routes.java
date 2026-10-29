package com.example.regress.fn;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.accept;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Formas de declarar rutas funcionales que el escáner perdía o leía mal (revisión de analyzer-spring). */
public class Routes {
    /** El ejemplo de la documentación de Spring: nest con un predicado que no es path. */
    public RouterFunction<ServerResponse> person() {
        return route()
                .path("/person", b -> b
                        .nest(accept("application/json"), b2 -> b2
                                .GET("/{id}", this::get)
                                .GET(this::list))
                        .POST(this::create))
                .build();
    }

    /** Un texto cargado antes de la ruta no es la ruta. */
    public RouterFunction<ServerResponse> three() {
        System.out.println("registering");
        return route().GET("/three", accept("application/json"), this::list).build();
    }

    /** Rutas declaradas en otro método y montadas con un prefijo. */
    public RouterFunction<ServerResponse> v1() {
        return nest(path("/v1"), common());
    }

    RouterFunction<ServerResponse> common() {
        return route(GET("/items"), this::list);
    }

    /** Un predicado con or: dos rutas para el mismo handler. */
    public RouterFunction<ServerResponse> either() {
        return route(GET("/a").or(GET("/b")), this::list);
    }

    ServerResponse get(ServerRequest r) { r.pathVariable("id"); return null; }
    ServerResponse list(ServerRequest r) { return null; }
    ServerResponse create(ServerRequest r) { return null; }
}
