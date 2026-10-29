package com.example.rs;
public class OrdersResource implements OrdersApi {
    public String create(String product, int units) { return "ok"; }
    public String search(Filter filter) { return "[]"; }
}
