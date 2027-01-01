package com.lfn.icip.training.util;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import com.lfn.icip.training.exception.TrainingException.ValidationException;

class CallerProjectTest {

	private final CallerProject caller = new CallerProject();

	@AfterEach
	void clear() {
		RequestContextHolder.resetRequestAttributes();
	}

	private static void withProjectHeader(String value) {
		MockHttpServletRequest request = new MockHttpServletRequest();
		if (value != null) {
			request.addHeader(CallerProject.HEADER, value);
		}
		RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request));
	}

	@Test
	void readsTheProjectHeader() {
		withProjectHeader("42");
		assertThat(caller.require()).isEqualTo(42L);
	}

	@Test
	void missingHeaderIsAValidationError() {
		withProjectHeader(null);
		assertThatThrownBy(caller::require).isInstanceOf(ValidationException.class);
	}

	@Test
	void nonNumericHeaderIsAValidationError() {
		withProjectHeader("abc");
		assertThatThrownBy(caller::require).isInstanceOf(ValidationException.class);
	}

	@Test
	void explicitProjectMustMatchTheHeader() {
		withProjectHeader("42");
		assertThat(caller.require(42L)).isEqualTo(42L);
		assertThat(caller.require(null)).isEqualTo(42L);
		assertThatThrownBy(() -> caller.require(7L)).isInstanceOf(ValidationException.class);
	}
}
