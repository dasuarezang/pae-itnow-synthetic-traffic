package com.example.q1;
public class TransfersResource implements TransfersApi {
  public String create(Transfer t) { return "ok"; }
  public String get(String id) { return id; }
}
