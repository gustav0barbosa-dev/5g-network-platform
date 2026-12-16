package com.ericsson.network.service;

import com.ericsson.network.dto.CellRequestDto;
import com.ericsson.network.dto.CellResponseDto;
import com.ericsson.network.exception.ResourceNotFoundException;
import com.ericsson.network.mapper.CellMapper;
import com.ericsson.network.model.Cell;
import com.ericsson.network.repository.CellRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
@RequiredArgsConstructor
public class CellService {

    private final CellRepository cellRepository;
    private final CellMapper cellMapper;

    // ==========================================
    // FIND - Buscar todas as células
    // ==========================================
    public List<CellResponseDto> findAll() {
        return cellMapper.toResponseDtoList(cellRepository.findAll());
    }

    // ==========================================
    // FIND - Buscar célula por ID
    // ==========================================
    public CellResponseDto findById(String id) {
        Cell cell = cellRepository.findById(id)
                .orElseThrow(() -> new ResourceNotFoundException("Célula não encontrada com ID: " + id));
        return cellMapper.toResponseDto(cell);
    }

    // ==========================================
    // FIND - Buscar célula por cellId
    // ==========================================
    public CellResponseDto findByCellId(String cellId) {
        Cell cell = cellRepository.findByCellId(cellId)
                .orElseThrow(() -> new ResourceNotFoundException("Célula não encontrada com cellId: " + cellId));
        return cellMapper.toResponseDto(cell);
    }

    // ==========================================
    // FIND - Buscar células por região
    // ==========================================
    public List<CellResponseDto> findByRegion(String region) {
        return cellMapper.toResponseDtoList(cellRepository.findByRegion(region));
    }

    // ==========================================
    // SAVE - Salvar nova célula
    // ==========================================
    public CellResponseDto save(CellRequestDto dto) {
        if (cellRepository.existsByCellId(dto.getCellId())) {
            throw new RuntimeException("Célula com cellId " + dto.getCellId() + " já existe");
        }

        Cell cell = cellMapper.toEntity(dto);
        Cell saved = cellRepository.save(cell);
        return cellMapper.toResponseDto(saved);
    }

    // ==========================================
    // UPDATE - Atualizar célula
    // ==========================================
    public CellResponseDto update(String id, CellRequestDto dto) {
        Cell existing = cellRepository.findById(id)
                .orElseThrow(() -> new ResourceNotFoundException("Célula não encontrada com ID: " + id));

        cellMapper.updateEntity(existing, dto);
        Cell updated = cellRepository.save(existing);
        return cellMapper.toResponseDto(updated);
    }

    // ==========================================
    // UPDATE - Atualizar status
    // ==========================================
    public CellResponseDto updateStatus(String id, String status) {
        Cell cell = cellRepository.findById(id)
                .orElseThrow(() -> new ResourceNotFoundException("Célula não encontrada com ID: " + id));

        cell.setStatus(status);
        Cell updated = cellRepository.save(cell);
        return cellMapper.toResponseDto(updated);
    }

    // ==========================================
    // DELETE - Deletar célula
    // ==========================================
    public void deleteById(String id) {
        if (!cellRepository.existsById(id)) {
            throw new ResourceNotFoundException("Célula não encontrada com ID: " + id);
        }
        cellRepository.deleteById(id);
    }

    // ==========================================
    // COUNT - Contar total de células
    // ==========================================
    public long countTotal() {
        return cellRepository.count();
    }

    // ==========================================
    // COUNT - Contar por status
    // ==========================================
    public long countByStatus(String status) {
        return cellRepository.countByStatus(status);
    }
}