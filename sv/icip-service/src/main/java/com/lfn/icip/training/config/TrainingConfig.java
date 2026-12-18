package com.lfn.icip.training.config;

import javax.sql.DataSource;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Training transaction and JDBC support. ICIP excludes DataSourceAutoConfiguration and declares several
 * transaction managers, so Spring Boot does not auto-configure a JdbcTemplate or TransactionTemplate; these
 * are bound to the primary DataSource / transaction manager (declared in DashboardDbConfig).
 */
@Configuration
public class TrainingConfig {

	@Bean
	public TransactionTemplate trainingTransactionTemplate(PlatformTransactionManager transactionManager) {
		return new TransactionTemplate(transactionManager);
	}

	@Bean
	public JdbcTemplate jdbcTemplate(DataSource dataSource) {
		return new JdbcTemplate(dataSource);
	}
}
