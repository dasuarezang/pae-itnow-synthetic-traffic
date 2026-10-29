package com.example.regress.fn3;

import static org.springframework.web.servlet.function.RouterFunctions.route;

import org.springframework.context.annotation.Bean;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

/** Monta Shared.h() desde dos grupos de profundidad: Shared.h() tiene los suyos y no debe perderlos. */
public class Deep {
    @Bean public RouterFunction<ServerResponse> deep() {
        return route().path("/p", b -> b.path("/q", b2 -> b2.add(Shared.h()))).build();
    }
}
