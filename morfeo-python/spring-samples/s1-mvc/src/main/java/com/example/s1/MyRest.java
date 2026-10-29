package com.example.s1;
import java.lang.annotation.*;
import org.springframework.web.bind.annotation.RestController;
// a company-wide meta-annotation
@Target(ElementType.TYPE) @Retention(RetentionPolicy.RUNTIME) @Documented @RestController
public @interface MyRest { }
