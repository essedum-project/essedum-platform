"""Unit tests for the structured prompt renderer (IG1453A)."""

import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
TEMPLATES_DIR = REPO_ROOT / "templates"

from a2a_telecom.prompt import (
    StructuredPrompt, Instruction, Variable,
    load_template, parse_template, resolve_variables,
    validate_required_variables, PromptValidationError,
    render_to_markdown, render_to_protojson,
)
from a2a_telecom.task_t import InteractionMode


class TestTemplateLoading:
    def test_load_basic_template(self):
        prompt = load_template(TEMPLATES_DIR / "basic_template.yaml")
        assert prompt.template_id == "basic_ict_task"
        assert prompt.interaction_mode == InteractionMode.NATURAL_LANGUAGE
        assert len(prompt.instructions) == 5

    def test_load_fault_diagnosis(self):
        prompt = load_template(TEMPLATES_DIR / "fault_diagnosis.yaml")
        assert prompt.template_id == "fault_diagnosis"
        assert len(prompt.instructions) == 5

    def test_parse_template_from_dict(self):
        data = {
            "name": "test_template",
            "interaction_mode": "HYBRID",
            "instructions": [
                {"name": "Section", "required": True, "content": "Text", "variables": []},
            ],
        }
        prompt = parse_template(data)
        assert prompt.template_id == "test_template"
        assert prompt.interaction_mode == InteractionMode.HYBRID
        assert len(prompt.instructions) == 1


class TestVariableResolution:
    def test_resolve_single_variable(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", required=True, content="Fix {{Issue}}", variables=[
                Variable(name="Issue", description="Issue ID"),
            ]),
        ])
        resolved = resolve_variables(prompt, {"Issue": "BUG-123"})
        assert "BUG-123" in resolved.instructions[0].content
        assert "{{Issue}}" not in resolved.instructions[0].content
        assert resolved.instructions[0].variables[0].value == "BUG-123"

    def test_resolve_multiple_variables(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", required=True,
                content="Fix {{Issue}} in {{Domain}}",
                variables=[
                    Variable(name="Issue", description="Issue ID"),
                    Variable(name="Domain", description="Domain"),
                ]),
        ])
        resolved = resolve_variables(prompt, {"Issue": "BUG-123", "Domain": "RAN"})
        assert "BUG-123" in resolved.instructions[0].content
        assert "RAN" in resolved.instructions[0].content

    def test_unresolved_variable_replaced_with_empty(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", required=True, content="Fix {{Issue}}", variables=[
                Variable(name="Issue", description="Issue ID"),
            ]),
        ])
        resolved = resolve_variables(prompt, {})
        # Declared variable with no value resolves to empty string
        assert "{{Issue}}" not in resolved.instructions[0].content
        assert resolved.instructions[0].variables[0].value == ""

    def test_undeclared_variable_preserved(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", required=True, content="Fix {{Undeclared}}", variables=[]),
        ])
        resolved = resolve_variables(prompt, {})
        # Variable not declared in variables list stays as placeholder
        assert "{{Undeclared}}" in resolved.instructions[0].content


class TestValidation:
    def test_resolved_prompt_passes(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", required=True, content="Fix BUG-123", variables=[
                Variable(name="Issue", value="BUG-123", description="Issue ID"),
            ]),
        ])
        validate_required_variables(prompt)  # Should not raise

    def test_unresolved_placeholder_raises(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", required=True, content="Fix {{Issue}}", variables=[
                Variable(name="Issue", description="Issue ID"),
            ]),
        ])
        with pytest.raises(PromptValidationError, match="Issue"):
            validate_required_variables(prompt)


class TestMarkdownRendering:
    def test_heading_structure(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Role", required=True, content="You are an expert."),
            Instruction(name="Task", required=True, content="Do the thing."),
            Instruction(name="Output", required=True, content="Return results."),
        ])
        md = render_to_markdown(prompt)
        assert "## Role" in md
        assert "## Task" in md
        assert "## Output" in md
        assert "You are an expert." in md

    def test_instruction_ordering(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="First", content="AAA"),
            Instruction(name="Second", content="BBB"),
            Instruction(name="Third", content="CCC"),
        ])
        md = render_to_markdown(prompt)
        assert md.index("## First") < md.index("## Second") < md.index("## Third")

    def test_empty_template(self):
        prompt = StructuredPrompt(instructions=[])
        md = render_to_markdown(prompt)
        assert md.strip() == ""


class TestProtoJsonRendering:
    def test_basic_structure(self):
        prompt = StructuredPrompt(
            instructions=[
                Instruction(name="Role", required=True, content="Expert", variables=[]),
            ],
            interaction_mode=InteractionMode.NATURAL_LANGUAGE,
            template_id="test",
        )
        pj = render_to_protojson(prompt)
        assert "instructions" in pj
        assert pj["interactionMode"] == "INTERACTION_MODE_NATURAL_LANGUAGE"
        assert pj["templateId"] == "test"
        assert pj["instructions"][0]["name"] == "Role"

    def test_variables_in_protojson(self):
        prompt = StructuredPrompt(instructions=[
            Instruction(name="Task", content="Fix it", variables=[
                Variable(name="Issue", value="BUG-1", description="The issue"),
            ]),
        ])
        pj = render_to_protojson(prompt)
        vars_pj = pj["instructions"][0]["variables"]
        assert len(vars_pj) == 1
        assert vars_pj[0]["name"] == "Issue"
        assert vars_pj[0]["value"] == "BUG-1"


class TestEndToEnd:
    def test_load_resolve_render(self):
        prompt = load_template(TEMPLATES_DIR / "fault_diagnosis.yaml")
        resolved = resolve_variables(prompt, {
            "Identifier": "INC-001",
            "Affected Objects": "DUB-RAN-042",
            "Fault Occurrence Time": "2026-04-02T10:15:00Z",
        })
        md = render_to_markdown(resolved)
        assert "## Role" in md
        assert "INC-001" in md
        assert "DUB-RAN-042" in md

        pj = render_to_protojson(resolved)
        assert len(pj["instructions"]) == 5
