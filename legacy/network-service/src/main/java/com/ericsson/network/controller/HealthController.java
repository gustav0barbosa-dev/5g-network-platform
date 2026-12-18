package com.ericsson.network.controller;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.HashMap;
import java.util.Map;

@RestController
public class HealthController {

    // ALTERE de @GetMapping("/") para @GetMapping("/health")
    @GetMapping("/health")
    public Map<String, String> home() {
        Map<String, String> response = new HashMap<>();
        response.put("status", "online");
        response.put("service", "5G Network Service");
        response.put("version", "2.4.1");
        response.put("message", "🚀 5G Intelligence Platform rodando!");
        return response;
    }
}