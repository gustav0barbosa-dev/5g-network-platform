package com.ericsson.network.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class OptimizationRequestDto {
    private String cellId;
    private String target; // MINIMIZE_ENERGY, MAXIMIZE_COVERAGE, BALANCE
    private String timeRange;
}