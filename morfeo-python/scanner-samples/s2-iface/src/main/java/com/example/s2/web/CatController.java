package com.example.s2.web;
import org.springframework.web.bind.annotation.*;
@RestController @RequestMapping("/cats") class CatController extends CrudController<Cat, Long> { }
