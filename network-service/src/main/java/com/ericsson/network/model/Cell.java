package com.ericsson.network.model;

import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Entity
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Table(name = "cells")
public class Cell {

    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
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