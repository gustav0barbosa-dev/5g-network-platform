package com.ericsson.network.repository;

import com.ericsson.network.model.Cell;
import com.ericsson.network.model.Metric;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

@Repository
public interface MetricRepository extends JpaRepository<Metric, String> {

    List<Metric> findByCellOrderByTimestampDesc(Cell cell);

    List<Metric> findByCellAndTimestampBetween(Cell cell, LocalDateTime start, LocalDateTime end);

    List<Metric> findByCellAndTimestampAfter(Cell cell, LocalDateTime timestamp);

    Optional<Metric> findFirstByCellOrderByTimestampDesc(Cell cell);

    @Query("SELECT AVG(m.rsrp) FROM Metric m WHERE m.cell = :cell AND m.timestamp BETWEEN :start AND :end")
    Double calculateAverageRsrp(@Param("cell") Cell cell, @Param("start") LocalDateTime start, @Param("end") LocalDateTime end);

    @Query("SELECT AVG(m.sinr) FROM Metric m WHERE m.cell = :cell AND m.timestamp BETWEEN :start AND :end")
    Double calculateAverageSinr(@Param("cell") Cell cell, @Param("start") LocalDateTime start, @Param("end") LocalDateTime end);

    @Query("SELECT AVG(m.throughputDL) FROM Metric m WHERE m.cell = :cell AND m.timestamp BETWEEN :start AND :end")
    Double calculateAverageThroughputDL(@Param("cell") Cell cell, @Param("start") LocalDateTime start, @Param("end") LocalDateTime end);

    @Query("SELECT MAX(m.connectionCount) FROM Metric m WHERE m.cell = :cell AND m.timestamp BETWEEN :start AND :end")
    Integer findMaxConnections(@Param("cell") Cell cell, @Param("start") LocalDateTime start, @Param("end") LocalDateTime end);

    void deleteByTimestampBefore(LocalDateTime date);
}