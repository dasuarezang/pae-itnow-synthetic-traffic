package com.example.s3;
import org.springframework.boot.CommandLineRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.ApplicationContext;
import org.springframework.stereotype.Component;
@Component @org.springframework.context.annotation.Lazy(false) @ConditionalOnProperty("dump")
class MappingDump implements org.springframework.beans.factory.SmartInitializingSingleton {
  private final ApplicationContext ctx;
  MappingDump(ApplicationContext ctx) { this.ctx = ctx; }
  public void afterSingletonsInstantiated() {
    ctx.getBeansOfType(org.springframework.web.reactive.result.method.annotation.RequestMappingHandlerMapping.class).forEach((n, m) ->
      m.getHandlerMethods().keySet().forEach(k -> System.out.println("DUMP annotated " + k)));
    ctx.getBeansOfType(org.springframework.web.reactive.function.server.support.RouterFunctionMapping.class).forEach((n, m) ->
      { if (m.getRouterFunction() != null) m.getRouterFunction().accept(new org.springframework.web.reactive.function.server.RouterFunctions.Visitor() {
        String prefix = "";
        java.util.Deque<String> stack = new java.util.ArrayDeque<>();
        public void startNested(org.springframework.web.reactive.function.server.RequestPredicate p) { stack.push(prefix); prefix = prefix + "[" + p + "] "; }
        public void endNested(org.springframework.web.reactive.function.server.RequestPredicate p) { prefix = stack.pop(); }
        public void route(org.springframework.web.reactive.function.server.RequestPredicate p, org.springframework.web.reactive.function.server.HandlerFunction<?> h) { System.out.println("DUMP functional " + prefix + p); }
        public void resources(java.util.function.Function<org.springframework.web.reactive.function.server.ServerRequest, reactor.core.publisher.Mono<org.springframework.core.io.Resource>> f) { }
        public void attributes(java.util.Map<String, Object> a) { }
        public void unknown(org.springframework.web.reactive.function.server.RouterFunction<?> r) { System.out.println("DUMP functional-unknown " + r); }
      }); });
    System.exit(0);
  }
}
