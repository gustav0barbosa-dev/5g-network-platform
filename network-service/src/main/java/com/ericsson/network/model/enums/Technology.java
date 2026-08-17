package com.ericsson.network.model.enums;

public enum Technology {
    FOUR_G("4G"),
    FIVE_G("5G");

    private final String value;

    Technology(String value) {
        this.value = value;
    }

    public String getValue() {
        return value;
    }
}