package com.lfn.icip.training.util;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.lfn.icip.training.exception.TrainingException.ValidationException;

class JsonSchemaFieldErrorsTest {

	private final ObjectMapper mapper = new ObjectMapper();

	@Test
	void parameterViolationIsKeyedByItsField() throws Exception {
		var schema = mapper.readTree("{\"type\":\"object\",\"properties\":{\"epochs\":{\"type\":\"integer\",\"maximum\":100}}}");
		var params = mapper.readTree("{\"epochs\":500}");

		assertThatThrownBy(() -> JsonSchemaLite.validateParams(schema, params))
				.isInstanceOfSatisfying(ValidationException.class, e ->
						assertThat(e.getFieldErrors()).containsOnlyKeys("params.epochs"));
	}

	@Test
	void missingRequiredParameterIsKeyedByItsField() throws Exception {
		var schema = mapper.readTree("{\"type\":\"object\",\"required\":[\"optimizer\"],\"properties\":{}}");
		var params = mapper.readTree("{}");

		assertThatThrownBy(() -> JsonSchemaLite.validateParams(schema, params))
				.isInstanceOfSatisfying(ValidationException.class, e ->
						assertThat(e.getFieldErrors()).containsOnlyKeys("params.optimizer"));
	}
}
