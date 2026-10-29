package com.example.mn;
import io.micronaut.http.HttpRequest;
import io.micronaut.http.annotation.*;
import java.util.List;
import java.util.Optional;
@Controller("/cards")
public class CardController {
    @Get("{?max,offset}") public List<Card> list(Optional<Integer> max, Optional<Integer> offset) { return List.of(); }
    @Get("/{number}") public Card one(String number, @Header String xChannel, HttpRequest<?> request) { return null; }
    @Post public Card create(@Body Card card) { return card; }
    @Delete("/{number}") public void cancel(@PathVariable String number) { }
    @Get(uris = {"/search", "/find"}) public List<Card> search(@QueryValue String holder) { return List.of(); }
    @Post("/{number}/limit") public void limit(String number, Card update) { }
    @Head("/{number}") public void exists(String number) { }
}
