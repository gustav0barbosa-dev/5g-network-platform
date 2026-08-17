package com.ericsson.network.model.enums;

public enum CellStatus {
    ONLINE("Online"),
    ATTENTION("Atenção"),
    CRITICAL("Crítico"),
    OFFLINE("Offline");

    private final String description;

    CellStatus(String description) {
        this.description = description;
    }

    public String getDescription() {
        return description;
    }
}