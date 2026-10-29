package org.springframework.data.repository;
import org.springframework.data.domain.Pageable;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public interface PagingAndSortingRepository<T, ID> extends Repository<T, ID> {
  Iterable<T> findAll(Pageable pageable);
}
