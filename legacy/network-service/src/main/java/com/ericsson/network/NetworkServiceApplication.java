package com.ericsson.network;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.ComponentScan;

@SpringBootApplication
@ComponentScan(basePackages = "com.ericsson.network")
public class NetworkServiceApplication {

    public static void main(String[] args) {
        SpringApplication.run(NetworkServiceApplication.class, args);
        System.out.println("🚀 5G Network Service iniciado!");
        System.out.println("📡 API disponível em: http://localhost:8081/api/v1/network");
    }
}