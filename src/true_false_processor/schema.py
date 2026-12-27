from __future__ import annotations

import copy
import json
from collections.abc import Iterable
from importlib.resources import files
from typing import Any, Final, Literal, Protocol, cast

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

QUESTIONNAIRE_SCHEMA_VERSION: Final = "1.0"
EVALUATION_RUN_SCHEMA_VERSION: Final = "1.0"
OVERRIDE_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_RESPONSES_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_SCORECARD_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_SNAPSHOT_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_TEMPLATE_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_BACKUP_MANIFEST_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_PACK_SCHEMA_VERSION: Final = "1.0"
WORKSPACE_FOLLOW_THROUGH_SCHEMA_VERSION: Final = "1.0"
TRUTH_LEDGER_SCHEMA_VERSION: Final = "1.0"
TRUTH_PROJECTION_SCHEMA_VERSION: Final = "nobodyworld.truth/effective-v1"
SchemaKind = Literal[
    "questionnaire",
    "evaluation-run",
    "override",
    "workspace",
    "workspace-responses",
    "workspace-scorecard",
    "workspace-snapshot",
    "workspace-template",
    "workspace-backup-manifest",
    "workspace-pack",
    "workspace-follow-through",
    "truth-ledger",
    "truth-projection",
]


class SchemaError(ValueError):
    """Raised when a supported document does not satisfy its explicit schema."""


class _DocumentValidator(Protocol):
    def iter_errors(self, instance: Any) -> Iterable[ValidationError]: ...


def _load_packaged_schema(resource_name: str) -> dict[str, Any]:
    resource = files("true_false_processor.schemas").joinpath(resource_name)
    raw = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError(f"packaged schema {resource_name} must contain a JSON object")
    schema = cast(dict[str, Any], raw)
    Draft202012Validator.check_schema(schema)
    return schema


def _build_override_schema(evaluation_schema: dict[str, Any]) -> dict[str, Any]:
    definitions = cast(dict[str, Any], evaluation_schema["$defs"])
    override = copy.deepcopy(cast(dict[str, Any], definitions["human_override"]))
    override.update(
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://nobodyworld.dev/schemas/true-false-processor/override-v1.schema.json",
            "title": "True/False Processor Human Override v1.0",
            "description": (
                "An accountable human review decision that remains separate from "
                "engine outcomes and evidence."
            ),
            "$defs": {
                "non_empty_string": copy.deepcopy(definitions["non_empty_string"]),
            },
        }
    )
    Draft202012Validator.check_schema(override)
    return override


_QUESTIONNAIRE_SCHEMA = _load_packaged_schema("questionnaire-v1.schema.json")
_EVALUATION_RUN_SCHEMA = _load_packaged_schema("evaluation-run-v1.schema.json")
_OVERRIDE_SCHEMA = _build_override_schema(_EVALUATION_RUN_SCHEMA)
_WORKSPACE_SCHEMA = _load_packaged_schema("workspace-v1.schema.json")
_WORKSPACE_RESPONSES_SCHEMA = _load_packaged_schema("workspace-responses-v1.schema.json")
_WORKSPACE_SCORECARD_SCHEMA = _load_packaged_schema("workspace-scorecard-v1.schema.json")
_WORKSPACE_SNAPSHOT_SCHEMA = _load_packaged_schema("workspace-snapshot-v1.schema.json")
_WORKSPACE_TEMPLATE_SCHEMA = _load_packaged_schema("workspace-template-v1.schema.json")
_WORKSPACE_BACKUP_MANIFEST_SCHEMA = _load_packaged_schema(
    "workspace-backup-manifest-v1.schema.json"
)
_WORKSPACE_PACK_SCHEMA = _load_packaged_schema("workspace-pack-v1.schema.json")
_WORKSPACE_FOLLOW_THROUGH_SCHEMA = _load_packaged_schema("workspace-follow-through-v1.schema.json")
_TRUTH_LEDGER_SCHEMA = _load_packaged_schema("truth-ledger-v1.schema.json")
_TRUTH_PROJECTION_SCHEMA = _load_packaged_schema("truth-projection-v1.schema.json")
_FORMAT_CHECKER = FormatChecker()
_QUESTIONNAIRE_VALIDATOR = Draft202012Validator(
    _QUESTIONNAIRE_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_EVALUATION_RUN_VALIDATOR = Draft202012Validator(
    _EVALUATION_RUN_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_OVERRIDE_VALIDATOR = Draft202012Validator(
    _OVERRIDE_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_VALIDATOR = Draft202012Validator(
    _WORKSPACE_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_RESPONSES_VALIDATOR = Draft202012Validator(
    _WORKSPACE_RESPONSES_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_SCORECARD_VALIDATOR = Draft202012Validator(
    _WORKSPACE_SCORECARD_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_SNAPSHOT_VALIDATOR = Draft202012Validator(
    _WORKSPACE_SNAPSHOT_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_TEMPLATE_VALIDATOR = Draft202012Validator(
    _WORKSPACE_TEMPLATE_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_BACKUP_MANIFEST_VALIDATOR = Draft202012Validator(
    _WORKSPACE_BACKUP_MANIFEST_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_PACK_VALIDATOR = Draft202012Validator(
    _WORKSPACE_PACK_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_WORKSPACE_FOLLOW_THROUGH_VALIDATOR = Draft202012Validator(
    _WORKSPACE_FOLLOW_THROUGH_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_TRUTH_LEDGER_VALIDATOR = Draft202012Validator(
    _TRUTH_LEDGER_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)
_TRUTH_PROJECTION_VALIDATOR = Draft202012Validator(
    _TRUTH_PROJECTION_SCHEMA,
    format_checker=_FORMAT_CHECKER,
)


def load_questionnaire_schema() -> dict[str, Any]:
    return copy.deepcopy(_QUESTIONNAIRE_SCHEMA)


def load_evaluation_run_schema() -> dict[str, Any]:
    return copy.deepcopy(_EVALUATION_RUN_SCHEMA)


def load_override_schema() -> dict[str, Any]:
    return copy.deepcopy(_OVERRIDE_SCHEMA)


def load_workspace_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_SCHEMA)


def load_workspace_responses_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_RESPONSES_SCHEMA)


def load_workspace_scorecard_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_SCORECARD_SCHEMA)


def load_workspace_snapshot_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_SNAPSHOT_SCHEMA)


def load_workspace_template_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_TEMPLATE_SCHEMA)


def load_workspace_backup_manifest_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_BACKUP_MANIFEST_SCHEMA)


def load_workspace_pack_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_PACK_SCHEMA)


def load_workspace_follow_through_schema() -> dict[str, Any]:
    return copy.deepcopy(_WORKSPACE_FOLLOW_THROUGH_SCHEMA)


def load_truth_ledger_schema() -> dict[str, Any]:
    return copy.deepcopy(_TRUTH_LEDGER_SCHEMA)


def load_truth_projection_schema() -> dict[str, Any]:
    return copy.deepcopy(_TRUTH_PROJECTION_SCHEMA)


def load_schema(kind: SchemaKind) -> dict[str, Any]:
    if kind == "questionnaire":
        return load_questionnaire_schema()
    if kind == "evaluation-run":
        return load_evaluation_run_schema()
    if kind == "override":
        return load_override_schema()
    if kind == "workspace":
        return load_workspace_schema()
    if kind == "workspace-responses":
        return load_workspace_responses_schema()
    if kind == "workspace-scorecard":
        return load_workspace_scorecard_schema()
    if kind == "workspace-snapshot":
        return load_workspace_snapshot_schema()
    if kind == "workspace-template":
        return load_workspace_template_schema()
    if kind == "workspace-backup-manifest":
        return load_workspace_backup_manifest_schema()
    if kind == "workspace-pack":
        return load_workspace_pack_schema()
    if kind == "workspace-follow-through":
        return load_workspace_follow_through_schema()
    if kind == "truth-ledger":
        return load_truth_ledger_schema()
    if kind == "truth-projection":
        return load_truth_projection_schema()
    raise ValueError(f"unsupported schema kind: {kind!r}")


def _error_sort_key(error: ValidationError) -> tuple[str, ...]:
    return tuple(str(part) for part in error.absolute_path)


def _safe_schema_path(error: ValidationError, root: str) -> str:
    """Render only field names supplied by our schema, never instance content."""
    path = root
    schema_path = tuple(error.absolute_schema_path)
    for index, part in enumerate(schema_path):
        if index and schema_path[index - 1] == "properties" and isinstance(part, str):
            path += f".{part}"
    return path


def _safe_constraint_message(error: ValidationError) -> str:
    """Describe a validation failure without jsonschema's instance repr."""
    validator = error.validator
    constraint = error.validator_value
    if validator == "required":
        required = tuple(constraint) if isinstance(constraint, list) else ()
        instance = error.instance if isinstance(error.instance, dict) else {}
        missing = next((name for name in required if name not in instance), None)
        if isinstance(missing, str):
            return f"is missing required property {missing!r}"
        return "is missing a required property"
    if validator == "additionalProperties":
        return "contains unsupported properties"
    if validator == "type":
        if isinstance(constraint, str):
            return f"must be of type {constraint}"
        return "has an unsupported value type"
    if validator == "maxLength" and isinstance(constraint, int):
        return f"must contain at most {constraint} characters"
    if validator == "minLength" and isinstance(constraint, int):
        return f"must contain at least {constraint} characters"
    if validator == "maxItems" and isinstance(constraint, int):
        return f"must contain at most {constraint} items"
    if validator == "minItems" and isinstance(constraint, int):
        return f"must contain at least {constraint} items"
    if validator == "uniqueItems":
        return "must not contain duplicate items"
    if validator == "enum":
        return "must be one of the allowed values"
    if validator == "const":
        return "must match the required constant"
    if validator == "pattern":
        return "must match the required identifier format"
    if validator == "format":
        return "must use the required format"
    if validator in {"minimum", "exclusiveMinimum"}:
        return "is below the allowed minimum"
    if validator in {"maximum", "exclusiveMaximum"}:
        return "is above the allowed maximum"
    if validator == "multipleOf":
        return "must use the required numeric increment"
    if validator == "oneOf":
        return "must match exactly one allowed schema"
    if validator in {"anyOf", "allOf", "not"}:
        return "does not match the required schema"
    return "does not satisfy the required schema constraint"


def _format_error(error: ValidationError, root: str) -> str:
    return f"{_safe_schema_path(error, root)}: {_safe_constraint_message(error)}"


def _validate_document(
    document: Any,
    validator: _DocumentValidator,
    *,
    root: str,
) -> None:
    errors = sorted(validator.iter_errors(document), key=_error_sort_key)
    if errors:
        raise SchemaError(_format_error(errors[0], root))


def validate_questionnaire_document(document: Any) -> None:
    _validate_document(document, _QUESTIONNAIRE_VALIDATOR, root="questionnaire")


def validate_evaluation_run_document(document: Any) -> None:
    _validate_document(document, _EVALUATION_RUN_VALIDATOR, root="evaluation_run")


def validate_override_document(document: Any) -> None:
    _validate_document(document, _OVERRIDE_VALIDATOR, root="override")


def validate_workspace_document(document: Any) -> None:
    _validate_document(document, _WORKSPACE_VALIDATOR, root="workspace")


def validate_workspace_responses_document(document: Any) -> None:
    _validate_document(document, _WORKSPACE_RESPONSES_VALIDATOR, root="workspace_responses")


def validate_workspace_scorecard_document(document: Any) -> None:
    _validate_document(document, _WORKSPACE_SCORECARD_VALIDATOR, root="workspace_scorecard")


def validate_workspace_snapshot_document(document: Any) -> None:
    _validate_document(document, _WORKSPACE_SNAPSHOT_VALIDATOR, root="workspace_snapshot")


def validate_workspace_template_document(document: Any) -> None:
    _validate_document(document, _WORKSPACE_TEMPLATE_VALIDATOR, root="workspace_template")


def validate_workspace_backup_manifest_document(document: Any) -> None:
    _validate_document(
        document,
        _WORKSPACE_BACKUP_MANIFEST_VALIDATOR,
        root="workspace_backup_manifest",
    )


def validate_workspace_pack_document(document: Any) -> None:
    _validate_document(document, _WORKSPACE_PACK_VALIDATOR, root="workspace_pack")


def validate_workspace_follow_through_document(document: Any) -> None:
    _validate_document(
        document,
        _WORKSPACE_FOLLOW_THROUGH_VALIDATOR,
        root="workspace_follow_through",
    )


def validate_truth_ledger_document(document: Any) -> None:
    _validate_document(document, _TRUTH_LEDGER_VALIDATOR, root="truth_ledger")


def validate_truth_projection_document(document: Any) -> None:
    _validate_document(document, _TRUTH_PROJECTION_VALIDATOR, root="truth_projection")
