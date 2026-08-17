package com.ericsson.network.config;

import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Contact;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.info.License;
import io.swagger.v3.oas.models.servers.Server;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.List;

@Configuration
public class OpenApiConfig {

    @Bean
    public OpenAPI customOpenAPI() {
        return new OpenAPI()
                .info(new Info()
                        .title("5G Network Intelligence Platform API")
                        .description("API para monitoramento, análise e otimização de redes 5G")
                        .version("2.4.1")
                        .contact(new Contact()
                                .name("Ericsson 5G Platform Team")
                                .email("support@5g-platform.com")
                                .url("https://www.ericsson.com"))
                        .license(new License()
                                .name("Ericsson Proprietary")
                                .url("https://www.ericsson.com/legal")))
                .servers(List.of(
                        new Server().url("http://localhost:8087").description("Desenvolvimento"),
                        new Server().url("https://staging.5g-platform.com").description("Staging"),
                        new Server().url("https://api.5g-platform.com").description("Produção")
                ));
    }
}