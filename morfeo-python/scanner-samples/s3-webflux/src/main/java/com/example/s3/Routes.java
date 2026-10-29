package com.example.s3;
import static org.springframework.web.reactive.function.server.RequestPredicates.*;
import static org.springframework.web.reactive.function.server.RouterFunctions.route;
import org.springframework.context.annotation.*;
import org.springframework.web.reactive.function.server.*;
import reactor.core.publisher.Mono;
@Configuration
class Routes {
  // style 1: static route() with RequestPredicates
  @Bean RouterFunction<ServerResponse> hello(Handler h) {
    return route(GET("/fn/hello"), h::hello).andRoute(POST("/fn/hello").and(accept(org.springframework.http.MediaType.APPLICATION_JSON)), h::create);
  }
  // style 3: static nest
  @Bean RouterFunction<ServerResponse> legacy(Handler h) {
    return RouterFunctions.nest(path("/legacy"), route(GET("/a"), h::hello).andRoute(POST("/b"), h::create));
  }
  // style 2: builder with nested path
  @Bean RouterFunction<ServerResponse> orders(Handler h) {
    return RouterFunctions.route()
        .path("/fn/orders", b -> b
            .GET("/{id}", h::hello)
            .GET("", h::hello)
            .POST("", h::create)
            .DELETE("/{id}", h::hello)
            .PUT("/{id}", h::order))
        .GET("/fn/status", h::hello)
        .build();
  }
}
@org.springframework.stereotype.Component
class Handler {
  record Order(String product, int units) { }
  Mono<ServerResponse> hello(ServerRequest r) { return ServerResponse.ok().bodyValue("hi"); }
  Mono<ServerResponse> order(ServerRequest r) {
    String id = r.pathVariable("id"); String fmt = r.queryParam("format").orElse("json");
    return r.bodyToMono(Order.class).flatMap(o -> ServerResponse.ok().bodyValue(id + fmt + o));
  }
  Mono<ServerResponse> create(ServerRequest r) { return ServerResponse.ok().build(); }
}
