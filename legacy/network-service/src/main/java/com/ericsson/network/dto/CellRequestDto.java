package com.ericsson.network.dto;

import jakarta.validation.constraints.*;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CellRequestDto {

    @NotBlank(message = "cellId é obrigatório")
    @Size(min = 3, max = 50, message = "cellId deve ter entre 3 e 50 caracteres")
    @Pattern(regexp = "^[A-Z0-9-]+$", message = "cellId deve conter apenas letras maiúsculas, números e hífens")
    private String cellId;

    @NotBlank(message = "region é obrigatório")
    @Size(min = 2, max = 100, message = "region deve ter entre 2 e 100 caracteres")
    private String region;

    @NotNull(message = "latitude é obrigatória")
    @Min(value = -90, message = "latitude deve ser entre -90 e 90")
    @Max(value = 90, message = "latitude deve ser entre -90 e 90")
    private Double latitude;

    @NotNull(message = "longitude é obrigatória")
    @Min(value = -180, message = "longitude deve ser entre -180 e 180")
    @Max(value = 180, message = "longitude deve ser entre -180 e 180")
    private Double longitude;

    @NotBlank(message = "technology é obrigatório")
    @Pattern(regexp = "^(4G|5G)$", message = "technology deve ser 4G ou 5G")
    private String technology;

    @Size(max = 10, message = "band deve ter no máximo 10 caracteres")
    private String band;

    @NotBlank(message = "status é obrigatório")
    @Pattern(regexp = "^(ONLINE|OFFLINE|ATTENTION|CRITICAL)$", 
             message = "status deve ser ONLINE, OFFLINE, ATTENTION ou CRITICAL")
    private String status;

    @Min(value = 0, message = "currentLoad deve ser maior ou igual a 0")
    @Max(value = 1, message = "currentLoad deve ser menor ou igual a 1")
    private Double currentLoad;

    @Min(value = 0, message = "energyConsumption deve ser maior ou igual a 0")
    private Double energyConsumption;

    @Min(value = 0, message = "maxCapacity deve ser maior ou igual a 0")
    private Integer maxCapacity;
}