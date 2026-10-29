package com.example.regress.fn3;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.POST;
import static org.springframework.web.servlet.function.RequestPredicates.accept;
import static org.springframework.web.servlet.function.RequestPredicates.all;
import static org.springframework.web.servlet.function.RequestPredicates.method;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** El PersonRouter de la documentación de Spring y otros predicados que no son GET("/x"). */
public class Person {
    @Bean public RouterFunction<ServerResponse> person() {
        return nest(path("/person"),
                nest(accept(MediaType.APPLICATION_JSON),
                        route(GET("/{id}"), this::get).andRoute(method(HttpMethod.GET), this::list))
                .andRoute(POST(""), this::create));
    }

    @Bean public RouterFunction<ServerResponse> builderRoute() {
        return route().route(GET("/br").and(accept(MediaType.APPLICATION_JSON)), this::list)
                .route(method(HttpMethod.POST).and(path("/br2")), this::create).build();
    }

    @Bean public RouterFunction<ServerResponse> methodPath() {
        return route(method(HttpMethod.GET).and(path("/mp")), this::list);
    }

    @Bean public RouterFunction<ServerResponse> anyMethod() {
        return route(path("/any"), this::list).andRoute(all(), this::list);
    }

    @Bean public RouterFunction<ServerResponse> loggerFirst() {
        if ("abc".equals(System.getenv("Y"))) System.out.println("x");
        String prop = (String) System.getProperties().get("zz");
        return route().GET(prop, this::list).GET("/lf", this::list).build();
    }

    ServerResponse get(ServerRequest r) { r.pathVariable("id"); return null; }
    ServerResponse list(ServerRequest r) { return null; }
    ServerResponse create(ServerRequest r) { return null; }
}
