package com.example.m1;
import io.micronaut.http.HttpResponse;
import io.micronaut.http.annotation.*;
import java.util.List;
// Micronaut: @Controller prefix, every verb, URI template with query expansion, implicit binding
@Controller("/cards")
public class CardController {
  @Get("{?max,offset}") public List<Card> list(java.util.Optional<Integer> max, java.util.Optional<Integer> offset) { return List.of(); }
  @Get("/{number}") public Card one(String number, @Header("X-Channel") String channel) { return null; }
  @Post public HttpResponse<Card> create(@Body Card card) { return HttpResponse.created(card); }
  @Put("/{number}") public Card update(String number, @Body Card card) { return card; }
  @Delete("/{number}") public void cancel(@PathVariable String number) { }
  @Patch("/{number}/limit") public Card limit(String number, @QueryValue long cents) { return null; }
  @Get(uris = {"/search", "/find"}) public List<Card> search(@QueryValue String holder) { return List.of(); }
  @Head("/{number}") public HttpResponse<?> exists(String number) { return HttpResponse.ok(); }
}
