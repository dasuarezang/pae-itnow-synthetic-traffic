package org.springframework.web.servlet.function;
import java.util.function.Consumer;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public abstract class RouterFunctions {
  public static <T extends ServerResponse> RouterFunction<T> route(RequestPredicate predicate, HandlerFunction<T> handler) { return null; }
  public static <T extends ServerResponse> RouterFunction<T> nest(RequestPredicate predicate, RouterFunction<T> routerFunction) { return null; }
  public static Builder route() { return null; }
  public interface Builder {
    Builder GET(String pattern, HandlerFunction<ServerResponse> handler);
    Builder GET(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder GET(HandlerFunction<ServerResponse> handler);
    Builder GET(RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder HEAD(String pattern, HandlerFunction<ServerResponse> handler);
    Builder HEAD(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder HEAD(HandlerFunction<ServerResponse> handler);
    Builder POST(String pattern, HandlerFunction<ServerResponse> handler);
    Builder POST(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder POST(HandlerFunction<ServerResponse> handler);
    Builder PUT(String pattern, HandlerFunction<ServerResponse> handler);
    Builder PUT(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder PUT(HandlerFunction<ServerResponse> handler);
    Builder PATCH(String pattern, HandlerFunction<ServerResponse> handler);
    Builder PATCH(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder PATCH(HandlerFunction<ServerResponse> handler);
    Builder DELETE(String pattern, HandlerFunction<ServerResponse> handler);
    Builder DELETE(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder DELETE(HandlerFunction<ServerResponse> handler);
    Builder OPTIONS(String pattern, HandlerFunction<ServerResponse> handler);
    Builder OPTIONS(String pattern, RequestPredicate predicate, HandlerFunction<ServerResponse> handler);
    Builder OPTIONS(HandlerFunction<ServerResponse> handler);
    Builder path(String pattern, Consumer<Builder> builderConsumer);
    Builder nest(RequestPredicate predicate, Consumer<Builder> builderConsumer);
    Builder route(RequestPredicate predicate, HandlerFunction<ServerResponse> handlerFunction);
    Builder add(RouterFunction<ServerResponse> routerFunction);
    RouterFunction<ServerResponse> build();
  }
}
