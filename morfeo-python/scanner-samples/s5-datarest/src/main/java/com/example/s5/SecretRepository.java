package com.example.s5;
import org.springframework.data.repository.CrudRepository;
import org.springframework.data.rest.core.annotation.RepositoryRestResource;
@RepositoryRestResource(exported = false)
public interface SecretRepository extends CrudRepository<Secret, Long> { }
