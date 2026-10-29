package com.example.s5;
import org.springframework.data.repository.CrudRepository;
import org.springframework.data.rest.core.annotation.*;
@RepositoryRestResource(path = "memo")
interface NoteRepository extends CrudRepository<Note, Long> {
  @Override @RestResource(exported = false) void deleteById(Long id);
  @Override @RestResource(exported = false) void delete(Note n);
}
