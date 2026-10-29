package com.example.regress.fn2;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.POST;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** De dónde sale el texto de una ruta (tercera revisión de analyzer-spring). */
public class Texts {
    static final String FINAL = "/final";
    static String nonFinal = "/nonfinal";
    String field = "/field";

    public RouterFunction<ServerResponse> a1() { String p = "/a1"; return route(GET(p), this::h); }
    public RouterFunction<ServerResponse> a2() { String p = "/a2"; System.out.println(p); return route(GET(p), this::h); }
    public RouterFunction<ServerResponse> a3() { String p = "/a3"; return route().GET(p, this::h).POST(p, this::h).build(); }
    public RouterFunction<ServerResponse> a4() { return route(GET(String.format("/a4/%s", "x")), this::h); }
    public RouterFunction<ServerResponse> a5() { return route(GET(FINAL), this::h); }
    public RouterFunction<ServerResponse> a6() { return route(GET(nonFinal), this::h); }
    public RouterFunction<ServerResponse> a7() { return route(GET(new StringBuilder("/a7").append("/x").toString()), this::h); }
    public RouterFunction<ServerResponse> a10() { String base = "/a10"; Objects.requireNonNull(base); return route(GET(base), this::h); }
    public RouterFunction<ServerResponse> a11(String base) { List<String> l = List.of("junk1"); return route(GET(base), this::h); }
    public RouterFunction<ServerResponse> a12() { return route().path(nonFinal, b -> b.GET("/x12", this::h)).build(); }
    public RouterFunction<ServerResponse> a13() { return nest(path(nonFinal), route(GET("/x13"), this::h)); }
    public RouterFunction<ServerResponse> a14() { return crud("/users14"); }
    RouterFunction<ServerResponse> crud(String base) { return route(GET(base), this::h).andRoute(POST(base), this::h); }
    public RouterFunction<ServerResponse> a15() { String p = "/a15"; String q = "/a15q"; return route(GET(p), this::h).andRoute(GET(q), this::q); }
    public RouterFunction<ServerResponse> a16() { Map<String, String> m = new HashMap<>(); return route(GET(m.get("k16")), this::h); }
    public RouterFunction<ServerResponse> a17() { return route(GET(field), this::h); }

    /** Dos métodos que se montan entre sí (recursión condicional). */
    public RouterFunction<ServerResponse> cyA(int n) { return n == 0 ? route(GET("/cyA"), this::h) : cyB(n - 1); }
    public RouterFunction<ServerResponse> cyB(int n) { return n == 0 ? route(GET("/cyB"), this::h) : cyA(n - 1); }

    /** Una sobrecarga que llama a la otra: no es recursión. */
    public RouterFunction<ServerResponse> ov() { return ov(1); }
    public RouterFunction<ServerResponse> ov(int n) { return route(GET("/ov"), this::h); }

    /** Un método montado en dos sitios. */
    RouterFunction<ServerResponse> users() { return route(GET("/users"), this::h); }
    public RouterFunction<ServerResponse> all() { return nest(path("/v1"), users()).andNest(path("/v2"), users()); }

    ServerResponse h(ServerRequest r) { return null; }
    ServerResponse q(ServerRequest r) { r.param("page"); return null; }
}
