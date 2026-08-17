package com.ericsson.network.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CellMetricsDto {
    private String cellId;
    private String region;
    private Double avgRsrp;
    private Double avgSinr;
    private Double avgThroughputDL;
    private Double avgThroughputUL;
    private Integer maxConnections;
    private Double avgHandoverSuccessRate;
    private Double totalEnergyConsumption;
    private String timeRange;
    private List<MetricDto> metrics;
}