package com.example.regress.flood;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

/** Cada método monta seis veces el siguiente y el último se monta a sí mismo: 6^9 montajes sin ninguna ruta. */
public class Chain {
    RouterFunction<ServerResponse> h0() { return h1().and(h1().and(h1().and(h1().and(h1().and(h1()))))); }
    RouterFunction<ServerResponse> h1() { return h2().and(h2().and(h2().and(h2().and(h2().and(h2()))))); }
    RouterFunction<ServerResponse> h2() { return h3().and(h3().and(h3().and(h3().and(h3().and(h3()))))); }
    RouterFunction<ServerResponse> h3() { return h4().and(h4().and(h4().and(h4().and(h4().and(h4()))))); }
    RouterFunction<ServerResponse> h4() { return h5().and(h5().and(h5().and(h5().and(h5().and(h5()))))); }
    RouterFunction<ServerResponse> h5() { return h6().and(h6().and(h6().and(h6().and(h6().and(h6()))))); }
    RouterFunction<ServerResponse> h6() { return h7().and(h7().and(h7().and(h7().and(h7().and(h7()))))); }
    RouterFunction<ServerResponse> h7() { return h8().and(h8().and(h8().and(h8().and(h8().and(h8()))))); }
    RouterFunction<ServerResponse> h8() { return h9().and(h9().and(h9().and(h9().and(h9().and(h9()))))); }
    RouterFunction<ServerResponse> h9() { return h9(); }
}
