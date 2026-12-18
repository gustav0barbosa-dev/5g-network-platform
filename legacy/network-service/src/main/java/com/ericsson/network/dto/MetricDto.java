package com.ericsson.network.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class MetricDto {
    private String id;
    private String cellId;
    private String timestamp;
    private Double rsrp;
    private Double sinr;
    private Double throughputDL;
    private Double throughputUL;
    private Integer connectionCount;
    private Double handoverSuccessRate;
    private Double energyConsumption;
    private Double cpuUtilization;
    private Double memoryUtilization;
    private String observations;
}