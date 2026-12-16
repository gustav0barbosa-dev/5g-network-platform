package com.ericsson.config;

import org.springframework.boot.SpringApplication;

public class TestConfigServiceApplication {

	public static void main(String[] args) {
		SpringApplication.from(ConfigServiceApplication::main).with(TestcontainersConfiguration.class).run(args);
	}

}
