package com.example.s4;
import static org.springframework.web.servlet.function.RouterFunctions.route;
import org.springframework.context.annotation.*;
import org.springframework.web.servlet.function.*;
import static org.springframework.web.servlet.function.RequestPredicates.*;
@Configuration
class Routes {
  record Limit(long cents) { }
  ServerResponse card(ServerRequest r) throws Exception {
    String card = r.pathVariable("card"); r.param("currency"); Limit l = r.body(Limit.class);
    return ServerResponse.ok().body(card + l);
  }
  @Bean RouterFunction<ServerResponse> accounts() {
    return route()
        .GET("/accounts", r -> ServerResponse.ok().body("[]"))
        .GET("/accounts/{id}", r -> ServerResponse.ok().body("{}"))
        .POST("/accounts", r -> ServerResponse.ok().build())
        .nest(RequestPredicates.path("/accounts/{id}/movements"), b -> b
            .GET("", r -> ServerResponse.ok().build())
            .PUT("/{mid}", r -> ServerResponse.ok().build()))
        .path("/v2", b -> b.nest(RequestPredicates.path("/cards"), c -> c.GET("/{card}", this::card)))
        .build();
  }
}
