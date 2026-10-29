package com.example.bank.web;
import org.springframework.web.bind.annotation.*;
@RestController @RequestMapping("/transfers")
public class TransferController {
  public record Transfer(String from, String to, long cents) { }
  @PostMapping public String create(@RequestBody Transfer t) { return "ok"; }
  @GetMapping("/{id}") public String get(@PathVariable String id) { return "{}"; }
}
