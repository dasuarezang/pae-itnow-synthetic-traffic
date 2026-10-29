package com.example.regress.fn;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Rutas heredadas: la subclase las monta con un prefijo (this.base() se compila con la subclase como dueña). */
public class BaseRoutes {
    RouterFunction<ServerResponse> base() {
        return route(GET("/b9"), this::inherited);
    }

    ServerResponse inherited(ServerRequest r) { return null; }
}
