package com.example.s1;
import jakarta.validation.Valid;
import org.springframework.stereotype.Controller;
import org.springframework.validation.BindingResult;
import org.springframework.web.bind.WebDataBinder;
import org.springframework.web.bind.annotation.*;
// petclinic style: views, @ModelAttribute forms, @InitBinder, several paths
@Controller
class OwnerController {
  static final String VIEW = "owners/createOrUpdateOwnerForm";
  @InitBinder public void setAllowedFields(WebDataBinder b) { b.setDisallowedFields("id"); }
  @GetMapping("/owners/new") public String initCreationForm() { return VIEW; }
  @PostMapping("/owners/new") public String processCreationForm(@Valid Owner owner, BindingResult r) { return "redirect:/owners/1"; }
  @GetMapping("/owners/find") public String initFindForm() { return "owners/findOwners"; }
  @GetMapping("/owners") public String processFindForm(@RequestParam(defaultValue = "1") int page, Owner owner) { return "owners/ownersList"; }
  @GetMapping("/owners/{ownerId}/edit") public String initUpdateOwnerForm(@PathVariable("ownerId") int ownerId) { return VIEW; }
  @PostMapping("/owners/{ownerId}/edit") public String processUpdateOwnerForm(@Valid Owner owner, BindingResult r, @PathVariable("ownerId") int ownerId) { return VIEW; }
  @GetMapping({"/", "/welcome"}) public String welcome() { return "welcome"; }
}
