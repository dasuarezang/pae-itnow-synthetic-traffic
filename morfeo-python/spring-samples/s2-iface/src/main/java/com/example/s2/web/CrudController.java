package com.example.s2.web;
import java.util.List;
import org.springframework.web.bind.annotation.*;
// generic base class, two subclasses with their own prefix
public abstract class CrudController<T, ID> {
  @GetMapping public List<T> all() { return List.of(); }
  @GetMapping("/{id}") public T one(@PathVariable ID id) { return null; }
  @PostMapping public T create(@RequestBody T body) { return body; }
}
