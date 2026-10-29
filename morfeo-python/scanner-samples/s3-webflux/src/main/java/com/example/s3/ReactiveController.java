package com.example.s3;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.*;
@RestController @RequestMapping("/reactive")
class ReactiveController {
  @GetMapping("/items") public Flux<String> items() { return Flux.just("a"); }
  @GetMapping("/items/{id}") public Mono<String> item(@PathVariable String id) { return Mono.just(id); }
}
