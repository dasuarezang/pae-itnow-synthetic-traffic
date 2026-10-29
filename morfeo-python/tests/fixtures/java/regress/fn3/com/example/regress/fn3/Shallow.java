package com.example.regress.fn3;

import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;

import org.springframework.context.annotation.Bean;
import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

/** Monta el mismo Shared.h() que Deep, pero sin grupos: sus rutas no dependen de quién lo montó antes. */
public class Shallow {
    @Bean public RouterFunction<ServerResponse> shallow() { return nest(path("/z"), Shared.h()); }
}
