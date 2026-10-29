package com.example.regress.fn;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.accept;
import static org.springframework.web.servlet.function.RequestPredicates.param;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.http.MediaType;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Formas de declarar rutas funcionales que el escáner perdía o leía mal (revisiones de analyzer-spring). */
public class Routes extends BaseRoutes {
    private final String base = computeBase();

    /** El ejemplo de la documentación de Spring: nest con un predicado que no es path. */
    public RouterFunction<ServerResponse> person() {
        return route()
                .path("/person", b -> b
                        .nest(accept(MediaType.APPLICATION_JSON), b2 -> b2
                                .GET("/{id}", this::get)
                                .GET(this::list))
                        .POST(this::create))
                .build();
    }

    /** Un texto cargado antes de la ruta no es la ruta. */
    public RouterFunction<ServerResponse> three() {
        System.out.println("registering");
        return route().GET("/three", accept(MediaType.APPLICATION_JSON), this::list).build();
    }

    /** Un predicado con dos textos: los dos son suyos, la ruta es /p1. */
    public RouterFunction<ServerResponse> p1() {
        return route().GET("/p1", param("k", "v"), this::list).build();
    }

    /** Rutas declaradas en otro método y montadas con un prefijo. */
    public RouterFunction<ServerResponse> v1() {
        return nest(path("/v1"), common());
    }

    RouterFunction<ServerResponse> common() {
        return route(GET("/items"), this::list);
    }

    /** Cinco niveles de métodos montados. */
    public RouterFunction<ServerResponse> d0() { return nest(path("/a"), d1()); }
    RouterFunction<ServerResponse> d1() { return nest(path("/b"), d2()); }
    RouterFunction<ServerResponse> d2() { return nest(path("/c"), d3()); }
    RouterFunction<ServerResponse> d3() { return nest(path("/d"), d4()); }
    RouterFunction<ServerResponse> d4() { return route(GET("/e"), this::list); }

    /** Un método que se llama a sí mismo. */
    public RouterFunction<ServerResponse> rec(int n) {
        return n == 0 ? route(GET("/rec"), this::list) : rec(n - 1);
    }

    /** Un método heredado montado con un prefijo. */
    public RouterFunction<ServerResponse> v9() {
        return nest(path("/v9"), base());
    }

    /** Un predicado con or: dos rutas para el mismo handler, con route() y con el builder. */
    public RouterFunction<ServerResponse> either() {
        return route(GET("/a").or(GET("/b")), this::list);
    }

    public RouterFunction<ServerResponse> eitherBuilder() {
        return route().GET(GET("/g1").or(GET("/g2")), this::list).build();
    }

    /** Ruta en un campo: se conoce en tiempo de ejecución, y el texto anterior no la sustituye. */
    public RouterFunction<ServerResponse> fromField() {
        System.out.println("hello");
        return route(GET(base), this::list);
    }

    static String computeBase() { return "/runtime"; }

    ServerResponse get(ServerRequest r) { r.pathVariable("id"); return null; }
    ServerResponse list(ServerRequest r) { return null; }
    ServerResponse create(ServerRequest r) { return null; }
}
