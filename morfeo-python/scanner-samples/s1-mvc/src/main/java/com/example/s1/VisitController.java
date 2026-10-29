package com.example.s1;
import org.springframework.web.bind.annotation.*;
// class-level prefix with a path variable, regex variable, method arrays, conditions, constants, placeholder
@RestController
@RequestMapping("/owners/{ownerId}/pets/{petId:\\d+}")
class VisitController {
  static final String VISITS = "/visits";
  @RequestMapping(value = VISITS, method = {RequestMethod.GET, RequestMethod.HEAD}) public String list(@PathVariable int ownerId, @PathVariable int petId) { return "[]"; }
  @PostMapping(path = VISITS + "/new", consumes = "application/json") public String add(@PathVariable int ownerId, @PathVariable int petId, @RequestBody Owner o) { return "ok"; }
  @GetMapping(value = "/report", params = "format=pdf") public String report() { return "pdf"; }
  @RequestMapping("/any") public String any() { return "any"; }
}
