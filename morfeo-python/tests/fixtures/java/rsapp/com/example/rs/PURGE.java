package com.example.rs;
import jakarta.ws.rs.HttpMethod;
import java.lang.annotation.*;
/** Un método HTTP propio, declarado con @HttpMethod. */
@Target(ElementType.METHOD) @Retention(RetentionPolicy.RUNTIME) @HttpMethod("PURGE")
public @interface PURGE { }
