package org.springframework.data.repository;
/** Stub de pruebas: solo las firmas que usa el escáner. */
public interface CrudRepository<T, ID> extends Repository<T, ID> {
  <S extends T> S save(S entity);
  java.util.Optional<T> findById(ID id);
  Iterable<T> findAll();
  void deleteById(ID id);
  void delete(T entity);
}
