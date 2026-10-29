package com.example.j1;
public class OrdersResource implements OrdersApi {
  public String create(String product, int units) { return "ok"; }
  public String get(String orderId) { return orderId; }
  public String search(Filter filter) { return "[]"; }
}
