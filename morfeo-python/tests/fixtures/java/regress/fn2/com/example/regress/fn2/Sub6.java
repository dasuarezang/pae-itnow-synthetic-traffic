package com.example.regress.fn2;

import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;

import org.springframework.web.servlet.function.RouterFunction;
import org.springframework.web.servlet.function.ServerResponse;

public class Sub6 extends Base6 {
    public RouterFunction<ServerResponse> api() { return nest(path("/v"), inherited()); }
}
