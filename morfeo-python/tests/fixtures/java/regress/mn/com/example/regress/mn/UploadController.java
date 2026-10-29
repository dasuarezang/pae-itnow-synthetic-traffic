package com.example.regress.mn;

import io.micronaut.http.annotation.Controller;
import io.micronaut.http.annotation.Get;
import io.micronaut.http.annotation.Post;
import io.micronaut.http.annotation.QueryValue;

/** Micronaut: varias URIs con un consumes, varios consumes en una URI y un parámetro array. */
@Controller("/mn")
public class UploadController {
    @Post(uris = {"/a", "/b"}, consumes = "application/json")
    public String two(String body) { return body; }

    @Post(value = "/c", consumes = {"application/json", "application/xml"})
    public String formats(String body) { return body; }

    @Get("/tags")
    public String tags(@QueryValue String[] tag) { return "ok"; }
}
