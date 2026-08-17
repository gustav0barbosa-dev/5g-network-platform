package com.ericsson.network.model;

import jakarta.persistence.*;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

@Data
@Entity
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Table(name = "metrics")
public class Metric {

    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private String id;

    @ManyToOne(fetch = FetchType.LAZY)
    @JoinColumn(name = "cell_id", nullable = false)
    private Cell cell;

    @Column(nullable = false)
    private LocalDateTime timestamp;

    @Column(name = "rsrp")
    private Double rsrp; // Reference Signal Received Power (dBm)

    @Column(name = "sinr")
    private Double sinr; // Signal-to-Interference-plus-Noise Ratio (dB)

    @Column(name = "throughput_dl")
    private Double throughputDL; // Download throughput (Mbps)

    @Column(name = "throughput_ul")
    private Double throughputUL; // Upload throughput (Mbps)

    @Column(name = "connection_count")
    private Integer connectionCount;

    @Column(name = "handover_success_rate")
    private Double handoverSuccessRate; // Percentual

    @Column(name = "energy_consumption")
    private Double energyConsumption; // kWh

    @Column(name = "cpu_utilization")
    private Double cpuUtilization; // Percentual

    @Column(name = "memory_utilization")
    private Double memoryUtilization; // Percentual

    @Column(columnDefinition = "TEXT")
    private String observations;
}