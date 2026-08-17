package com.ericsson.network.controller;

import com.ericsson.network.dto.CellRequestDto;
import com.ericsson.network.dto.CellResponseDto;
import com.ericsson.network.service.CellService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.ExampleObject;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/v1/network/cells")
@RequiredArgsConstructor
@Tag(name = "Células 5G", description = "Endpoints para gerenciamento de células 5G")
public class CellController {

    private final CellService cellService;

    // ==========================================
    // GET - Listar todas as células
    // ==========================================
    @GetMapping
    @Operation(summary = "Listar todas as células", description = "Retorna todas as células 5G cadastradas")
    @ApiResponse(responseCode = "200", description = "Lista retornada com sucesso")
    public ResponseEntity<List<CellResponseDto>> getAllCells() {
        return ResponseEntity.ok(cellService.findAll());
    }

    // ==========================================
    // GET - Buscar célula por ID
    // ==========================================
    @GetMapping("/{id}")
    @Operation(summary = "Buscar célula por ID", description = "Retorna uma célula específica pelo seu ID")
    @ApiResponses({
        @ApiResponse(responseCode = "200", description = "Célula encontrada"),
        @ApiResponse(responseCode = "404", description = "Célula não encontrada")
    })
    public ResponseEntity<CellResponseDto> getCellById(@PathVariable String id) {
        return ResponseEntity.ok(cellService.findById(id));
    }

    // ==========================================
    // GET - Buscar célula por cellId
    // ==========================================
    @GetMapping("/cell-id/{cellId}")
    @Operation(summary = "Buscar célula por cellId", description = "Retorna uma célula pelo seu identificador único")
    @ApiResponses({
        @ApiResponse(responseCode = "200", description = "Célula encontrada"),
        @ApiResponse(responseCode = "404", description = "Célula não encontrada")
    })
    public ResponseEntity<CellResponseDto> getCellByCellId(@PathVariable String cellId) {
        return ResponseEntity.ok(cellService.findByCellId(cellId));
    }

    // ==========================================
    // GET - Buscar células por região
    // ==========================================
    @GetMapping("/region/{region}")
    @Operation(summary = "Buscar células por região", description = "Retorna todas as células de uma região específica")
    @ApiResponse(responseCode = "200", description = "Lista retornada com sucesso")
    public ResponseEntity<List<CellResponseDto>> getCellsByRegion(@PathVariable String region) {
        return ResponseEntity.ok(cellService.findByRegion(region));
    }

    // ==========================================
    // GET - Estatísticas
    // ==========================================
    @GetMapping("/stats")
    @Operation(summary = "Estatísticas das células", description = "Retorna estatísticas agregadas de todas as células")
    @ApiResponse(responseCode = "200", description = "Estatísticas retornadas com sucesso")
    public ResponseEntity<Map<String, Object>> getStats() {
        Map<String, Object> stats = new HashMap<>();
        stats.put("total", cellService.countTotal());
        stats.put("online", cellService.countByStatus("ONLINE"));
        stats.put("attention", cellService.countByStatus("ATTENTION"));
        stats.put("critical", cellService.countByStatus("CRITICAL"));
        stats.put("offline", cellService.countByStatus("OFFLINE"));
        return ResponseEntity.ok(stats);
    }

    // ==========================================
    // POST - Criar célula
    // ==========================================
    @PostMapping
    @Operation(summary = "Criar nova célula", description = "Cadastra uma nova célula 5G")
    @ApiResponses({
        @ApiResponse(responseCode = "201", description = "Célula criada com sucesso"),
        @ApiResponse(responseCode = "400", description = "Dados inválidos")
    })
    public ResponseEntity<CellResponseDto> createCell(
            @Valid @RequestBody 
            @io.swagger.v3.oas.annotations.parameters.RequestBody(
                description = "Dados da célula a ser criada",
                required = true,
                content = @Content(
                    examples = @ExampleObject(
                        value = """
                        {
                          "cellId": "CELL-001",
                          "region": "Zona Sul",
                          "latitude": -23.5505,
                          "longitude": -46.6333,
                          "technology": "5G",
                          "band": "n78",
                          "status": "ONLINE",
                          "currentLoad": 0.45,
                          "energyConsumption": 2.1,
                          "maxCapacity": 1000
                        }
                        """
                    )
                )
            ) 
            CellRequestDto dto) {
        CellResponseDto created = cellService.save(dto);
        return ResponseEntity.status(HttpStatus.CREATED).body(created);
    }

    // ==========================================
    // PUT - Atualizar célula
    // ==========================================
    @PutMapping("/{id}")
    @Operation(summary = "Atualizar célula", description = "Atualiza uma célula existente pelo seu ID")
    @ApiResponses({
        @ApiResponse(responseCode = "200", description = "Célula atualizada com sucesso"),
        @ApiResponse(responseCode = "404", description = "Célula não encontrada"),
        @ApiResponse(responseCode = "400", description = "Dados inválidos")
    })
    public ResponseEntity<CellResponseDto> updateCell(
            @PathVariable String id,
            @Valid @RequestBody CellRequestDto dto) {
        CellResponseDto updated = cellService.update(id, dto);
        return ResponseEntity.ok(updated);
    }

    // ==========================================
    // PATCH - Atualizar status
    // ==========================================
    @PatchMapping("/{id}/status")
    @Operation(summary = "Atualizar status da célula", description = "Atualiza apenas o status de uma célula")
    @ApiResponses({
        @ApiResponse(responseCode = "200", description = "Status atualizado com sucesso"),
        @ApiResponse(responseCode = "404", description = "Célula não encontrada")
    })
    public ResponseEntity<CellResponseDto> updateCellStatus(
            @PathVariable String id,
            @RequestParam 
            @Parameter(description = "Novo status da célula", example = "OFFLINE")
            String status) {
        CellResponseDto updated = cellService.updateStatus(id, status);
        return ResponseEntity.ok(updated);
    }

    // ==========================================
    // DELETE - Deletar célula
    // ==========================================
    @DeleteMapping("/{id}")
    @Operation(summary = "Deletar célula", description = "Remove uma célula do sistema")
    @ApiResponses({
        @ApiResponse(responseCode = "204", description = "Célula deletada com sucesso"),
        @ApiResponse(responseCode = "404", description = "Célula não encontrada")
    })
    public ResponseEntity<Void> deleteCell(@PathVariable String id) {
        cellService.deleteById(id);
        return ResponseEntity.noContent().build();
    }
}