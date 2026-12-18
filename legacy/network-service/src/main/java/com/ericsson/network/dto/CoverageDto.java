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
public class CoverageDto {
    private String region;
    private Double coveragePercentage;
    private Integer totalCells;
    private Integer onlineCells;
    private Integer attentionCells;
    private Integer criticalCells;
    private Integer offlineCells;
    private List<CellDto> cells;
}