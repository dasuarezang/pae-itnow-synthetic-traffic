package com.example.extra.data;

import org.springframework.data.repository.CrudRepository;

/** No pública y sin anotación: no se publica. */
interface HiddenRepository extends CrudRepository<Category, String> { }
