package com.example.bank;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.web.bind.annotation.*;
@SpringBootApplication public class BankApp {
  public static void main(String[] a) { SpringApplication.run(BankApp.class, a); }
  @RestController static class Health { @GetMapping("/ping") String ping() { return "pong"; } }
}
