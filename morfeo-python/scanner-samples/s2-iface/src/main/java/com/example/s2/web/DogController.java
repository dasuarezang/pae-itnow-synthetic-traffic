package com.example.s2.web;
import org.springframework.web.bind.annotation.*;
@RestController @RequestMapping("/dogs") class DogController extends CrudController<Dog, String> {
  @DeleteMapping("/{id}") public void remove(@PathVariable String id) { }
}
