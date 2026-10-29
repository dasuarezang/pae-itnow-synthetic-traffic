package com.example.s2.api;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
// what openapi-generator writes (interfaceOnly): mappings on the interface
public interface PetsApi {
  @RequestMapping(method = RequestMethod.GET, value = "/pets", produces = {"application/json"})
  default ResponseEntity<String> listPets(@RequestParam(value = "limit", required = false) Integer limit) { return ResponseEntity.ok("[]"); }
  @RequestMapping(method = RequestMethod.POST, value = "/pets", consumes = {"application/json"})
  ResponseEntity<Void> addPet(@RequestBody PetDto pet);
  @RequestMapping(method = RequestMethod.GET, value = "/pets/{petId}")
  ResponseEntity<PetDto> getPet(@PathVariable("petId") Integer petId);
}
