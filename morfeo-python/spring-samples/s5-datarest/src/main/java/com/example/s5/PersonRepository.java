package com.example.s5;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.repository.query.Param;
import org.springframework.data.rest.core.annotation.*;
@RepositoryRestResource(path = "people", collectionResourceRel = "people")
public interface PersonRepository extends JpaRepository<Person, Long> {
  List<Person> findByLastName(@Param("name") String name);
  @RestResource(path = "first") List<Person> findByFirstName(@Param("first") String first);
}
