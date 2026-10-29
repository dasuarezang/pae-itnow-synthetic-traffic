package org.acme.admin;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/** Librería de terceros con un controlador propio: no es de la aplicación y no se escanea. */
@RestController
public class AdminController {
    @GetMapping("/acme/admin")
    public String admin() { return "x"; }
}
