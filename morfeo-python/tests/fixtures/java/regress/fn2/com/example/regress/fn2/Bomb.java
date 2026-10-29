package com.example.regress.fn2;

import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerRequest;
import org.springframework.web.servlet.function.ServerResponse;

/** Cada nivel monta tres veces el siguiente: 3^16 rutas. Un jar así no debe colgar el escaneo. */
public class Bomb {
    RouterFunction<ServerResponse> m0() { return m1().andNest(path("/a"), m1()).andNest(path("/b"), m1()); }
    RouterFunction<ServerResponse> m1() { return m2().andNest(path("/a"), m2()).andNest(path("/b"), m2()); }
    RouterFunction<ServerResponse> m2() { return m3().andNest(path("/a"), m3()).andNest(path("/b"), m3()); }
    RouterFunction<ServerResponse> m3() { return m4().andNest(path("/a"), m4()).andNest(path("/b"), m4()); }
    RouterFunction<ServerResponse> m4() { return m5().andNest(path("/a"), m5()).andNest(path("/b"), m5()); }
    RouterFunction<ServerResponse> m5() { return m6().andNest(path("/a"), m6()).andNest(path("/b"), m6()); }
    RouterFunction<ServerResponse> m6() { return m7().andNest(path("/a"), m7()).andNest(path("/b"), m7()); }
    RouterFunction<ServerResponse> m7() { return m8().andNest(path("/a"), m8()).andNest(path("/b"), m8()); }
    RouterFunction<ServerResponse> m8() { return m9().andNest(path("/a"), m9()).andNest(path("/b"), m9()); }
    RouterFunction<ServerResponse> m9() { return m10().andNest(path("/a"), m10()).andNest(path("/b"), m10()); }
    RouterFunction<ServerResponse> m10() { return m11().andNest(path("/a"), m11()).andNest(path("/b"), m11()); }
    RouterFunction<ServerResponse> m11() { return m12().andNest(path("/a"), m12()).andNest(path("/b"), m12()); }
    RouterFunction<ServerResponse> m12() { return m13().andNest(path("/a"), m13()).andNest(path("/b"), m13()); }
    RouterFunction<ServerResponse> m13() { return m14().andNest(path("/a"), m14()).andNest(path("/b"), m14()); }
    RouterFunction<ServerResponse> m14() { return m15().andNest(path("/a"), m15()).andNest(path("/b"), m15()); }
    RouterFunction<ServerResponse> m15() { return m16().andNest(path("/a"), m16()).andNest(path("/b"), m16()); }
    RouterFunction<ServerResponse> m16() { return route(GET("/x"), this::h); }

    ServerResponse h(ServerRequest r) { return null; }
}
