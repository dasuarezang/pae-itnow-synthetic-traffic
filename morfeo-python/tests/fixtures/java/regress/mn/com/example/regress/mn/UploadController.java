package com.example.regress.mn;

import io.micronaut.http.annotation.Controller;
import io.micronaut.http.annotation.Post;

/** Micronaut: varias URIs con un consumes, y varios consumes en una URI. */
@Controller("/mn")
public class UploadController {
    @Post(uris = {"/a", "/b"}, consumes = "application/json")
    public String two(String body) { return body; }

    @Post(value = "/c", consumes = {"application/json", "application/xml"})
    public String formats(String body) { return body; }
}
