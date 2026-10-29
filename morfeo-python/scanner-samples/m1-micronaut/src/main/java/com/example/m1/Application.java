package com.example.m1;
import io.micronaut.context.ApplicationContext;
import io.micronaut.runtime.Micronaut;
import io.micronaut.web.router.Router;
public class Application {
  public static void main(String[] args) {
    if (args.length > 0 && args[0].equals("--dump")) {
      // test helper: the routes Micronaut's own router has, without starting the server
      try (ApplicationContext ctx = ApplicationContext.run()) {
        ctx.getBean(Router.class).uriRoutes().forEach(r -> System.out.println("DUMP annotated {" + r.getHttpMethodName() + " [" + r.getUriMatchTemplate() + "]}"));
      }
      return;
    }
    Micronaut.run(Application.class, args);
  }
}
