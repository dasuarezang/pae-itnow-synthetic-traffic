package com.example.regress.fn2;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

/** Base de Sub6: el test la quita del jar y hace a Sub6 superclase de sí misma (un jar corrupto). */
public class Base6 {
    public RouterFunction<ServerResponse> inherited() { return route(GET("/inh"), r -> null); }
}
