package com.example.regress.fn3;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.RouterFunctions;
import org.springframework.web.servlet.function.ServerResponse;

/** Un helper con dos grupos anidados, montado desde Deep y desde Shallow. */
public class Shared {
    static RouterFunction<ServerResponse> h() {
        return RouterFunctions.route().path("/h", b -> b.path("/i", b2 -> b2.GET("/j", r -> null))).build();
    }
}
