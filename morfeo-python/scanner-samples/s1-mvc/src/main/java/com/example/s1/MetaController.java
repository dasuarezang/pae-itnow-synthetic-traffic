package com.example.s1;
import org.springframework.web.bind.annotation.*;
@MyRest @RequestMapping("/meta")
class MetaController { @GetMapping("/ping") public String ping() { return "pong"; } }
