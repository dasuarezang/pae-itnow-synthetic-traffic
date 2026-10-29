package com.example.s5;
import org.springframework.data.repository.PagingAndSortingRepository;
import org.springframework.data.repository.CrudRepository;
public interface AddressRepository extends CrudRepository<Address, Long>, PagingAndSortingRepository<Address, Long> { }
