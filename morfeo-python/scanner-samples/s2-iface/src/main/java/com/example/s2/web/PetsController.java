package com.example.s2.web;
import com.example.s2.api.*;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
@RestController @RequestMapping("/api")
class PetsController implements PetsApi {
  public ResponseEntity<Void> addPet(PetDto pet) { return ResponseEntity.ok().build(); }
  public ResponseEntity<PetDto> getPet(Integer petId) { return ResponseEntity.ok(new PetDto(petId, "x", "cat")); }
}
