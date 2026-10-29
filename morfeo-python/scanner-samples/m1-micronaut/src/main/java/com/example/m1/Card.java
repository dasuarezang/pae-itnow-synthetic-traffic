package com.example.m1;
import io.micronaut.serde.annotation.Serdeable;
@Serdeable public record Card(String number, String holder, long limitCents) { }
