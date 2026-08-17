package com.ericsson.network.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CellResponseDto {

    private String id;
    private String cellId;
    private String region;
    private Double latitude;
    private Double longitude;
    private String technology;
    private String band;
    private String status;
    private Double currentLoad;
    private Double energyConsumption;
    private Integer maxCapacity;
}