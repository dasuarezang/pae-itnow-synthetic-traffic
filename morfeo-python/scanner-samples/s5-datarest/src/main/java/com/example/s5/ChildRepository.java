package com.example.s5;
import org.springframework.data.repository.PagingAndSortingRepository;
import org.springframework.data.repository.CrudRepository;
public interface ChildRepository extends CrudRepository<Child, Long>, PagingAndSortingRepository<Child, Long> { }
