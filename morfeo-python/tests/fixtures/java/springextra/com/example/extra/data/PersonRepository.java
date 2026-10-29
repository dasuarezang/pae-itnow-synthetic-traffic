package com.example.extra.data;

import java.util.List;
import org.springframework.data.domain.Pageable;
import org.springframework.data.repository.CrudRepository;
import org.springframework.data.repository.PagingAndSortingRepository;
import org.springframework.data.repository.query.Param;
import org.springframework.data.rest.core.annotation.RestResource;

/** Sin anotación: ruta por defecto, el plural de la entidad (people). */
public interface PersonRepository extends CrudRepository<Person, Long>, PagingAndSortingRepository<Person, Long> {
    List<Person> findByLastName(@Param("name") String name, Pageable pageable);

    @RestResource(path = "first")
    List<Person> findByFirstName(@Param("first") String first);

    @RestResource(exported = false)
    List<Person> findByIdIn(@Param("ids") List<Long> ids);

    default long countAll() { return 0; }
}
