package com.ericsson.network.mapper;

import com.ericsson.network.dto.CellRequestDto;
import com.ericsson.network.dto.CellResponseDto;
import com.ericsson.network.model.Cell;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.stream.Collectors;

@Component
public class CellMapper {

    // ==========================================
    // REQUEST -> ENTITY (para criação/atualização)
    // ==========================================
    public Cell toEntity(CellRequestDto dto) {
        if (dto == null) {
            return null;
        }

        return Cell.builder()
                .cellId(dto.getCellId())
                .region(dto.getRegion())
                .latitude(dto.getLatitude())
                .longitude(dto.getLongitude())
                .technology(dto.getTechnology())
                .band(dto.getBand())
                .status(dto.getStatus())
                .currentLoad(dto.getCurrentLoad())
                .energyConsumption(dto.getEnergyConsumption())
                .maxCapacity(dto.getMaxCapacity())
                .build();
    }

    // ==========================================
    // ENTITY -> RESPONSE (para retorno)
    // ==========================================
    public CellResponseDto toResponseDto(Cell entity) {
        if (entity == null) {
            return null;
        }

        return CellResponseDto.builder()
                .id(entity.getId())
                .cellId(entity.getCellId())
                .region(entity.getRegion())
                .latitude(entity.getLatitude())
                .longitude(entity.getLongitude())
                .technology(entity.getTechnology())
                .band(entity.getBand())
                .status(entity.getStatus())
                .currentLoad(entity.getCurrentLoad())
                .energyConsumption(entity.getEnergyConsumption())
                .maxCapacity(entity.getMaxCapacity())
                .build();
    }

    // ==========================================
    // LISTA DE ENTITIES -> LISTA DE RESPONSE
    // ==========================================
    public List<CellResponseDto> toResponseDtoList(List<Cell> entities) {
        if (entities == null || entities.isEmpty()) {
            return List.of();
        }

        return entities.stream()
                .map(this::toResponseDto)
                .collect(Collectors.toList());
    }

    // ==========================================
    // ATUALIZAR ENTITY COM DTO (para PUT/PATCH)
    // ==========================================
    public void updateEntity(Cell entity, CellRequestDto dto) {
        if (dto == null || entity == null) {
            return;
        }

        if (dto.getCellId() != null) {
            entity.setCellId(dto.getCellId());
        }
        if (dto.getRegion() != null) {
            entity.setRegion(dto.getRegion());
        }
        if (dto.getLatitude() != null) {
            entity.setLatitude(dto.getLatitude());
        }
        if (dto.getLongitude() != null) {
            entity.setLongitude(dto.getLongitude());
        }
        if (dto.getTechnology() != null) {
            entity.setTechnology(dto.getTechnology());
        }
        if (dto.getBand() != null) {
            entity.setBand(dto.getBand());
        }
        if (dto.getStatus() != null) {
            entity.setStatus(dto.getStatus());
        }
        if (dto.getCurrentLoad() != null) {
            entity.setCurrentLoad(dto.getCurrentLoad());
        }
        if (dto.getEnergyConsumption() != null) {
            entity.setEnergyConsumption(dto.getEnergyConsumption());
        }
        if (dto.getMaxCapacity() != null) {
            entity.setMaxCapacity(dto.getMaxCapacity());
        }
    }
}