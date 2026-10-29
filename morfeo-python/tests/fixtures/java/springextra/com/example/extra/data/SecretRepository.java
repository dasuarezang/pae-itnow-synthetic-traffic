package com.example.extra.data;

import org.springframework.data.repository.CrudRepository;
import org.springframework.data.rest.core.annotation.RepositoryRestResource;

/** exported = false: no se publica. */
@RepositoryRestResource(exported = false)
public interface SecretRepository extends CrudRepository<Secret, Long> { }
