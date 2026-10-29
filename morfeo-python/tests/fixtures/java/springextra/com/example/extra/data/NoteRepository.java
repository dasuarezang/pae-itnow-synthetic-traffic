package com.example.extra.data;

import org.springframework.data.repository.CrudRepository;
import org.springframework.data.rest.core.annotation.RepositoryRestResource;
import org.springframework.data.rest.core.annotation.RestResource;

/** No pública pero anotada: se publica, en /memo y sin DELETE. */
@RepositoryRestResource(path = "memo")
interface NoteRepository extends CrudRepository<Note, Long> {
    @Override
    @RestResource(exported = false)
    void deleteById(Long id);
}
