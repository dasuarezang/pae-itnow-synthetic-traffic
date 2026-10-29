package com.example.j1;
import jakarta.ws.rs.ApplicationPath;
import org.glassfish.jersey.server.ResourceConfig;
// prefix of every resource
@ApplicationPath("/shop")
public class ShopApplication extends ResourceConfig {
  public ShopApplication() { packages("com.example.j1"); }
}
