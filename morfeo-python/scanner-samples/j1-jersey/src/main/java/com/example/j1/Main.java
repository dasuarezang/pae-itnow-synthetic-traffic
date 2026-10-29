package com.example.j1;
import jakarta.ws.rs.*;
import java.lang.reflect.Method;
import java.util.*;
import org.glassfish.jersey.server.model.*;
// test helper: prints the routes Jersey's own resource model sees (with --dump), without starting a server
public class Main {
  public static void main(String[] args) {
    String prefix = ShopApplication.class.getAnnotation(ApplicationPath.class).value();
    List<Class<?>> roots = List.of(ProductResource.class, OrdersResource.class, Health.class, Arrays.class);
    for (Class<?> c : roots) walk(Resource.from(c), prefix, new HashSet<>());
  }
  static void walk(Resource r, String base, Set<Class<?>> seen) {
    String path = join(base, r.getPath());
    for (ResourceMethod m : r.getResourceMethods()) System.out.println("DUMP annotated {" + m.getHttpMethod() + " [" + norm(path) + "]}");
    if (r.getResourceLocator() != null) locator(r.getResourceLocator(), path, seen);
    for (Resource child : r.getChildResources()) walk(child, path, seen);
  }
  static void locator(ResourceMethod loc, String path, Set<Class<?>> seen) {
    Class<?> target = loc.getInvocable().getRawResponseType();
    if (!seen.add(target)) return;
    Resource sub = Resource.from(target);
    if (sub == null) sub = Resource.builder(target).build();
    for (ResourceMethod m : sub.getResourceMethods()) System.out.println("DUMP annotated {" + m.getHttpMethod() + " [" + norm(path) + "]}");
    for (Resource child : sub.getChildResources()) walk(child, path, seen);
  }
  static String join(String a, String b) { return (a == null ? "" : a) + "/" + (b == null ? "" : b); }
  static String norm(String p) { p = p.replaceAll("/+", "/"); if (p.length() > 1 && p.endsWith("/")) p = p.substring(0, p.length() - 1); return p.replaceAll("\\{\\s*(\\w+)\\s*:\\s*", "{$1:"); }
}
