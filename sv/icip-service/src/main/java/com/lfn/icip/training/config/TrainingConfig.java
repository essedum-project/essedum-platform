package com.lfn.icip.training.config;

import javax.sql.DataSource;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Training transaction and JDBC support. ICIP excludes DataSourceAutoConfiguration and declares several
 * transaction managers, so Spring Boot does not auto-configure a JdbcTemplate or TransactionTemplate.
 */
@Configuration
public class TrainingConfig {

	/** Name of the transaction manager that owns the training repositories and entities (see ICIPDbConfig). */
	static final String TRAINING_TRANSACTION_MANAGER = "icipTransactionManager";

	/**
	 * Bound to the manager of the entity manager factory that the training repositories use, not to the @Primary
	 * one (DashboardDbConfig). On the wrong manager, {@code tx.execute(...)} opens no transaction for these
	 * repositories, so {@code lockByRunUuid} (PESSIMISTIC_WRITE) fails with "Query requires transaction be in
	 * progress", which broke stop, resume, approve, the status poller and the pod-callback ingestor.
	 */
	@Bean
	public TransactionTemplate trainingTransactionTemplate(
			@Qualifier(TRAINING_TRANSACTION_MANAGER) PlatformTransactionManager transactionManager) {
		return new TransactionTemplate(transactionManager);
	}

	@Bean
	public JdbcTemplate jdbcTemplate(DataSource dataSource) {
		return new JdbcTemplate(dataSource);
	}
}
