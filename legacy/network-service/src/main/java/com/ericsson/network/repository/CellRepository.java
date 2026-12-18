package com.ericsson.network.repository;

import com.ericsson.network.model.Cell;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Optional;

@Repository
public interface CellRepository extends JpaRepository<Cell, String> {

    Optional<Cell> findByCellId(String cellId);

    List<Cell> findByRegion(String region);

    List<Cell> findByStatus(String status);

    long countByStatus(String status);

    boolean existsByCellId(String cellId);
}