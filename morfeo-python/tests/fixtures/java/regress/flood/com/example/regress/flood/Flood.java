package com.example.regress.flood;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.context.annotation.Bean;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

/** Ocho @Bean que montan 3^9 rutas cada uno: el tope de cada método no basta, hace falta uno de todo el jar. */
public class Flood {
    @Bean public RouterFunction<ServerResponse> r1() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r2() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r3() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r4() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r5() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r6() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r7() { return f0(); }
    @Bean public RouterFunction<ServerResponse> r8() { return f0(); }

    static RouterFunction<ServerResponse> f0() { return f1().andNest(path("/a"), f1()).andNest(path("/b"), f1()); }
    static RouterFunction<ServerResponse> f1() { return f2().andNest(path("/a"), f2()).andNest(path("/b"), f2()); }
    static RouterFunction<ServerResponse> f2() { return f3().andNest(path("/a"), f3()).andNest(path("/b"), f3()); }
    static RouterFunction<ServerResponse> f3() { return f4().andNest(path("/a"), f4()).andNest(path("/b"), f4()); }
    static RouterFunction<ServerResponse> f4() { return f5().andNest(path("/a"), f5()).andNest(path("/b"), f5()); }
    static RouterFunction<ServerResponse> f5() { return f6().andNest(path("/a"), f6()).andNest(path("/b"), f6()); }
    static RouterFunction<ServerResponse> f6() { return f7().andNest(path("/a"), f7()).andNest(path("/b"), f7()); }
    static RouterFunction<ServerResponse> f7() { return f8().andNest(path("/a"), f8()).andNest(path("/b"), f8()); }
    static RouterFunction<ServerResponse> f8() { return f9().andNest(path("/a"), f9()).andNest(path("/b"), f9()); }
    static RouterFunction<ServerResponse> f9() { return route(GET("/x"), r -> null); }
}
