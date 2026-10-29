package com.example.mn;
import io.micronaut.http.annotation.*;
@Controller
public class HealthController {
    @Get("/ping") public String ping() { return "pong"; }
}
