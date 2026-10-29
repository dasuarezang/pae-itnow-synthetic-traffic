package com.example.s1;
import org.springframework.web.bind.annotation.*;
@RestController
@RequestMapping("${app.api}/vets")
class ApiController {
  @GetMapping public String list() { return "[]"; }
  @GetMapping("/{id}") public String one(@PathVariable Long id) { return "{}"; }
  @DeleteMapping("/{id}") public void delete(@PathVariable Long id) { }
  @PutMapping("/{id}") public String put(@PathVariable Long id, @RequestBody Owner o) { return "{}"; }
  @PatchMapping("/{id}") public String patch(@PathVariable Long id, @RequestBody Owner o) { return "{}"; }
}
