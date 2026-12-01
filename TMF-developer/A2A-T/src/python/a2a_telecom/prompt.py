"""Structured prompt renderer implementing the IG1453A framework.

Provides template loading, variable resolution, and prompt rendering
to markdown and ProtoJSON formats.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from a2a_telecom.task_t import InteractionMode, _serialize


# ---------------------------------------------------------------------------
# Data models (matching a2a_telecom.proto StructuredPrompt messages)
# ---------------------------------------------------------------------------

@dataclass
class Variable:
    """A ``{{variable}}`` slot within an instruction."""
    name: str = ""
    value: str = ""
    description: str = ""


@dataclass
class Instruction:
    """A single ``##`` heading block within a structured prompt."""
    name: str = ""
    required: bool = False
    content: str = ""
    variables: list[Variable] = field(default_factory=list)


@dataclass
class StructuredPrompt:
    """Top-level prompt container following IG1453A syntax."""
    instructions: list[Instruction] = field(default_factory=list)
    interaction_mode: InteractionMode = InteractionMode.UNSPECIFIED
    template_id: str = ""


# ---------------------------------------------------------------------------
# Template loading
# ---------------------------------------------------------------------------

def load_template(template_path: str | Path) -> StructuredPrompt:
    """Load a YAML template file and parse into a ``StructuredPrompt``.

    Args:
        template_path: Path to a YAML template file.

    Returns:
        Parsed ``StructuredPrompt`` instance with unresolved variables.
    """
    path = Path(template_path)
    with open(path) as f:
        data = yaml.safe_load(f)
    return parse_template(data)


def parse_template(data: dict[str, Any]) -> StructuredPrompt:
    """Parse a template dict (from YAML or JSON) into a ``StructuredPrompt``.

    Expected format::

        name: "template_name"
        version: "1.0"
        profile: "task-t"
        interaction_mode: "NL"
        instructions:
          - name: "Section Name"
            required: true
            content: "Text with {{variable}} placeholders"
            variables:
              - name: "variable"
                description: "What this variable represents"
                required: true
    """
    mode_map = {
        "NL": InteractionMode.NATURAL_LANGUAGE,
        "STRUCTURED": InteractionMode.STRUCTURED,
        "HYBRID": InteractionMode.HYBRID,
    }
    mode_str = data.get("interaction_mode", "NL")
    mode = mode_map.get(mode_str.upper(), InteractionMode.UNSPECIFIED)

    instructions = []
    for instr_data in data.get("instructions", []):
        variables = []
        for var_data in instr_data.get("variables", []):
            variables.append(Variable(
                name=var_data.get("name", ""),
                value=var_data.get("value", ""),
                description=var_data.get("description", ""),
            ))
        instructions.append(Instruction(
            name=instr_data.get("name", ""),
            required=instr_data.get("required", False),
            content=instr_data.get("content", ""),
            variables=variables,
        ))

    return StructuredPrompt(
        instructions=instructions,
        interaction_mode=mode,
        template_id=data.get("name", ""),
    )


# ---------------------------------------------------------------------------
# Variable resolution
# ---------------------------------------------------------------------------

class PromptValidationError(ValueError):
    """Raised when a prompt fails validation."""


def resolve_variables(
    prompt: StructuredPrompt,
    variables: dict[str, str],
) -> StructuredPrompt:
    """Replace ``{{variable}}`` placeholders with resolved values.

    Args:
        prompt: The prompt with unresolved placeholders.
        variables: Mapping of variable name to resolved value.

    Returns:
        A new ``StructuredPrompt`` with resolved content and variable values.
    """
    new_instructions = []
    for instr in prompt.instructions:
        new_content = instr.content
        new_vars = []
        for var in instr.variables:
            resolved_value = variables.get(var.name, var.value)
            new_vars.append(Variable(
                name=var.name,
                value=resolved_value,
                description=var.description,
            ))
            # Replace placeholder in content
            new_content = new_content.replace(
                f"{{{{{var.name}}}}}", resolved_value
            )
        # Also replace any {{var}} not declared in variables list
        for var_name, var_value in variables.items():
            new_content = new_content.replace(
                f"{{{{{var_name}}}}}", var_value
            )
        new_instructions.append(Instruction(
            name=instr.name,
            required=instr.required,
            content=new_content,
            variables=new_vars,
        ))

    return StructuredPrompt(
        instructions=new_instructions,
        interaction_mode=prompt.interaction_mode,
        template_id=prompt.template_id,
    )


def validate_required_variables(prompt: StructuredPrompt) -> None:
    """Ensure all required variables have non-empty values.

    Raises:
        PromptValidationError: If any required variable has no value.
    """
    for instr in prompt.instructions:
        for var in instr.variables:
            # Check if placeholder still present in content
            placeholder = f"{{{{{var.name}}}}}"
            if placeholder in instr.content and not var.value:
                raise PromptValidationError(
                    f"Required variable '{var.name}' in instruction "
                    f"'{instr.name}' has no value"
                )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_to_markdown(prompt: StructuredPrompt) -> str:
    """Render a prompt to markdown format with ``##`` heading structure.

    Each instruction becomes a ``## Heading`` section per IG1453A.

    Returns:
        Markdown string.
    """
    lines = []
    for instr in prompt.instructions:
        lines.append(f"## {instr.name}")
        lines.append("")
        lines.append(instr.content)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_to_protojson(prompt: StructuredPrompt) -> dict[str, Any]:
    """Serialize a ``StructuredPrompt`` to ProtoJSON format.

    Returns:
        ProtoJSON-compatible dict with lowerCamelCase fields.
    """
    return _serialize(prompt)
