"""Semantic and structural validation for generated SoftwareSpecification objects."""

import keyword
from typing import Any
from backend.schemas.specification import SoftwareSpecification


SUPPORTED_EXECUTION_TYPES = ("pure_function", "stateful_function")
SUPPORTED_LANGUAGES = ("python",)


class SpecificationValidator:
    """Validates that an extracted specification is structurally sound and MVP-executable."""

    def validate(self, spec: SoftwareSpecification) -> dict[str, Any]:
        """Return validation status, clarification flag, errors, and warnings."""
        errors: list[str] = []
        warnings: list[str] = []

        if spec.language.lower() not in SUPPORTED_LANGUAGES:
            errors.append(
                f"Language '{spec.language}' is not supported by the current MVP"
            )

        if not spec.entry_point.isidentifier() or keyword.iskeyword(spec.entry_point):
            errors.append(f"Invalid entry_point: {spec.entry_point}")

        parameter_names = [param.name for param in spec.parameters]
        if len(parameter_names) != len(set(parameter_names)):
            errors.append("Duplicate parameter names")

        for name in parameter_names:
            if not name.isidentifier() or keyword.iskeyword(name):
                errors.append(f"Invalid parameter: {name}")

        seen_optional = False
        for param in spec.parameters:
            if not param.required:
                seen_optional = True
            elif seen_optional:
                warnings.append(
                    f"Required parameter '{param.name}' appears after an optional parameter"
                )

        if not spec.functional_requirements:
            errors.append("At least one functional requirement is required")

        property_ids = [prop.property_id for prop in spec.behavioural_properties]
        if len(property_ids) != len(set(property_ids)):
            errors.append("Duplicate behavioural property IDs")

        if not spec.behavioural_properties:
            warnings.append("No behavioural properties defined")

        if spec.task_type == "authentication" and not spec.security_requirements:
            warnings.append(
                "Authentication task has no explicit security requirements defined"
            )

        param_name_set = set(parameter_names)
        for idx, example in enumerate(spec.examples):
            unknown_keys = set(example.inputs.keys()) - param_name_set
            if unknown_keys and param_name_set:
                warnings.append(
                    f"Example {idx + 1} references unknown parameter(s): {sorted(unknown_keys)}"
                )

        if spec.unresolved_requirements:
            warnings.extend(spec.unresolved_requirements)

        if spec.execution_type not in SUPPORTED_EXECUTION_TYPES:
            errors.append("Execution type not supported by the current MVP")

        return {
            "valid": len(errors) == 0,
            "requires_clarification": bool(spec.unresolved_requirements),
            "errors": errors,
            "warnings": warnings,
        }
