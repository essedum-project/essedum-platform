package com.lfn.icip.training.util;

import java.util.Iterator;
import java.util.Map;
import java.util.Set;

import com.fasterxml.jackson.databind.JsonNode;
import com.lfn.icip.training.exception.TrainingException.ValidationException;

/**
 * Minimal JSON Schema (draft 2020-12 subset) validator for template params: type, required, enum, minimum, maximum,
 * minLength, maxLength, pattern.
 * Stands in for networknt/json-schema-validator, which is not on the classpath. Replace with the library when it is
 * added to pom.xml; the call sites only use {@link #validateSchema(JsonNode)} and {@link #validateParams(JsonNode, JsonNode)}.
 */
public final class JsonSchemaLite {

	private static final Set<String> TYPES = Set.of("object", "array", "string", "number", "integer", "boolean", "null");

	private JsonSchemaLite() {
	}

	/** Structural check of a schema saved with a template. */
	public static void validateSchema(JsonNode schema) {
		if (schema == null || !schema.isObject()) {
			throw new ValidationException("param_schema must be a JSON object");
		}
		if (schema.has("type") && !"object".equals(schema.get("type").asText())) {
			throw new ValidationException("param_schema.type must be 'object'");
		}
		JsonNode props = schema.get("properties");
		if (props != null) {
			if (!props.isObject()) {
				throw new ValidationException("param_schema.properties must be an object");
			}
			Iterator<Map.Entry<String, JsonNode>> it = props.fields();
			while (it.hasNext()) {
				Map.Entry<String, JsonNode> e = it.next();
				JsonNode type = e.getValue().get("type");
				if (type != null && !TYPES.contains(type.asText())) {
					throw new ValidationException("param_schema.properties." + e.getKey() + ".type is not a valid JSON type");
				}
			}
		}
		JsonNode required = schema.get("required");
		if (required != null && !required.isArray()) {
			throw new ValidationException("param_schema.required must be an array");
		}
	}

	/** Validates params against a schema; throws 422 with the first violation. */
	public static void validateParams(JsonNode schema, JsonNode params) {
		if (params == null || !params.isObject()) {
			throw new ValidationException("params must be a JSON object");
		}
		JsonNode required = schema.get("required");
		if (required != null) {
			for (JsonNode name : required) {
				if (!params.has(name.asText())) {
					throw ValidationException.field("params." + name.asText(), "is required");
				}
			}
		}
		JsonNode props = schema.get("properties");
		if (props == null) {
			return;
		}
		Iterator<Map.Entry<String, JsonNode>> it = props.fields();
		while (it.hasNext()) {
			Map.Entry<String, JsonNode> e = it.next();
			JsonNode value = params.get(e.getKey());
			if (value == null) {
				continue;
			}
			checkProperty(e.getKey(), e.getValue(), value);
		}
	}

	private static void checkProperty(String name, JsonNode rule, JsonNode value) {
		JsonNode type = rule.get("type");
		if (type != null && !matchesType(type.asText(), value)) {
			throw ValidationException.field("params." + name, "must be of type " + type.asText());
		}
		JsonNode enumNode = rule.get("enum");
		if (enumNode != null && enumNode.isArray()) {
			boolean ok = false;
			for (JsonNode allowed : enumNode) {
				ok |= allowed.equals(value);
			}
			if (!ok) {
				throw ValidationException.field("params." + name, "is not one of the allowed values");
			}
		}
		if (value.isTextual()) {
			String text = value.asText();
			JsonNode minLength = rule.get("minLength");
			JsonNode maxLength = rule.get("maxLength");
			JsonNode pattern = rule.get("pattern");
			if (minLength != null && text.length() < minLength.asInt()) {
				throw ValidationException.field("params." + name, "must be at least " + minLength.asInt() + " characters");
			}
			if (maxLength != null && text.length() > maxLength.asInt()) {
				throw ValidationException.field("params." + name, "must be at most " + maxLength.asInt() + " characters");
			}
			if (pattern != null && pattern.isTextual() && !matchesPattern(pattern.asText(), text)) {
				throw ValidationException.field("params." + name, "does not match the required format");
			}
		}
		if (value.isNumber()) {
			JsonNode min = rule.get("minimum");
			JsonNode max = rule.get("maximum");
			if (min != null && value.asDouble() < min.asDouble()) {
				throw ValidationException.field("params." + name, "must be >= " + min.asText());
			}
			if (max != null && value.asDouble() > max.asDouble()) {
				throw ValidationException.field("params." + name, "must be <= " + max.asText());
			}
		}
	}

	/** JSON Schema patterns are unanchored (a match anywhere in the string). */
	private static boolean matchesPattern(String regex, String text) {
		try {
			return java.util.regex.Pattern.compile(regex).matcher(text).find();
		} catch (java.util.regex.PatternSyntaxException e) {
			throw new ValidationException("param_schema pattern is not a valid regular expression");
		}
	}

	private static boolean matchesType(String type, JsonNode value) {
		return switch (type) {
			case "object" -> value.isObject();
			case "array" -> value.isArray();
			case "string" -> value.isTextual();
			case "number" -> value.isNumber();
			case "integer" -> value.isIntegralNumber();
			case "boolean" -> value.isBoolean();
			case "null" -> value.isNull();
			default -> true;
		};
	}
}
