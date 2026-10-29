package com.example.bank;
import org.springframework.boot.CommandLineRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.ApplicationContext;
import org.springframework.stereotype.Component;
// test helper: prints every route Spring registered, then exits (run with --dump=true --server.port=-1)
@Component @ConditionalOnProperty("dump")
class MappingDump implements CommandLineRunner {
  private final ApplicationContext ctx;
  MappingDump(ApplicationContext ctx) { this.ctx = ctx; }
  public void run(String... args) {
    ctx.getBeansOfType(org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping.class).forEach((n, m) ->
      m.getHandlerMethods().keySet().forEach(k -> System.out.println("DUMP annotated " + k)));
    ctx.getBeansOfType(org.springframework.web.servlet.function.support.RouterFunctionMapping.class).forEach((n, m) ->
      { if (m.getRouterFunction() != null) m.getRouterFunction().accept(new org.springframework.web.servlet.function.RouterFunctions.Visitor() {
        String prefix = "";
        java.util.Deque<String> stack = new java.util.ArrayDeque<>();
        public void startNested(org.springframework.web.servlet.function.RequestPredicate p) { stack.push(prefix); prefix = prefix + "[" + p + "] "; }
        public void endNested(org.springframework.web.servlet.function.RequestPredicate p) { prefix = stack.pop(); }
        public void route(org.springframework.web.servlet.function.RequestPredicate p, org.springframework.web.servlet.function.HandlerFunction<?> h) { System.out.println("DUMP functional " + prefix + p); }
        public void resources(java.util.function.Function<org.springframework.web.servlet.function.ServerRequest, java.util.Optional<org.springframework.core.io.Resource>> f) { }
        public void attributes(java.util.Map<String, Object> a) { }
        public void unknown(org.springframework.web.servlet.function.RouterFunction<?> r) { System.out.println("DUMP functional-unknown " + r); }
      }); });
    
    System.exit(0);
  }
}
