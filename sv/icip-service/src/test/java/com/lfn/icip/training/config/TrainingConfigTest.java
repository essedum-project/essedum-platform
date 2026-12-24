package com.lfn.icip.training.config;

import static org.assertj.core.api.Assertions.assertThat;

import java.lang.reflect.Method;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * The training repositories live on the icip entity manager factory. A TransactionTemplate on any other transaction
 * manager (the @Primary one is DashboardDbConfig's) starts no transaction for them, and the pessimistic-lock query
 * lockByRunUuid then fails at runtime with "Query requires transaction be in progress" (stop returned HTTP 500).
 * Pin the binding here, because nothing else fails until a run is stopped or polled.
 */
class TrainingConfigTest {

	@Test
	void transactionTemplateIsBoundToTheIcipTransactionManager() throws Exception {
		Method bean = TrainingConfig.class.getMethod("trainingTransactionTemplate", PlatformTransactionManager.class);

		Qualifier qualifier = bean.getParameters()[0].getAnnotation(Qualifier.class);

		assertThat(qualifier).as("TransactionManager parameter must be qualified").isNotNull();
		assertThat(qualifier.value()).isEqualTo("icipTransactionManager");
	}

	@Test
	void transactionTemplateUsesTheManagerItIsGiven() {
		PlatformTransactionManager manager = org.mockito.Mockito.mock(PlatformTransactionManager.class);

		TransactionTemplate template = new TrainingConfig().trainingTransactionTemplate(manager);

		assertThat(template.getTransactionManager()).isSameAs(manager);
	}
}
