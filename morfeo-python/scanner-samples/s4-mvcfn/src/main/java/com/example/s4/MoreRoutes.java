package com.example.s4;
import static org.springframework.web.servlet.function.RequestPredicates.GET;
import static org.springframework.web.servlet.function.RequestPredicates.accept;
import static org.springframework.web.servlet.function.RequestPredicates.path;
import static org.springframework.web.servlet.function.RouterFunctions.nest;
import static org.springframework.web.servlet.function.RouterFunctions.route;
import org.springframework.context.annotation.*;
import org.springframework.http.MediaType;
import org.springframework.web.servlet.function.*;
// patterns from the code review of analyzer-spring: nest with accept(), a text before the route, routes mounted
// from another method, and an or() predicate
@Configuration
class MoreRoutes {
  ServerResponse ok(ServerRequest r) { return ServerResponse.ok().build(); }
  @Bean RouterFunction<ServerResponse> person() {   // the example of the Spring reference documentation
    return route()
        .path("/person", b -> b
            .nest(accept(MediaType.APPLICATION_JSON), b2 -> b2
                .GET("/{id}", this::ok)
                .GET(this::ok))
            .POST(this::ok))
        .build();
  }
  @Bean RouterFunction<ServerResponse> three() {
    System.out.println("registering");
    return route().GET("/three", accept(MediaType.APPLICATION_JSON), this::ok).build();
  }
  @Bean RouterFunction<ServerResponse> v1() { return nest(path("/v1"), common()); }
  RouterFunction<ServerResponse> common() { return route(GET("/items"), this::ok); }
  @Bean RouterFunction<ServerResponse> either() { return route(GET("/a").or(GET("/b")), this::ok); }
}
