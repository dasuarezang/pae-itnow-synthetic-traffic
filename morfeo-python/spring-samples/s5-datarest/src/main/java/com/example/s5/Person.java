package com.example.s5;
import jakarta.persistence.*;
@Entity public class Person { @Id @GeneratedValue public Long id; public String firstName; public String lastName; }
