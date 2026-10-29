package com.example.extra.web;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** Controlador en otro módulo (BOOT-INF/lib/extra-web-1.0.jar), mismo paquete que la aplicación. */
@RestController
@RequestMapping("/transfers")
public class TransferController {
    @GetMapping("/{id}")
    public String get(@PathVariable String id) { return id; }
}
