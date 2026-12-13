"""Minimal JSON Schema 2020-12 validator (CONTRACT §16, C6).

Supports exactly this subset: `type`, `properties`, `required`, `items`,
`enum`, `const`, `minimum`, `minItems`, `pattern`, `additionalProperties`.
The annotations `$schema`, `$id`, `title` and `description` are accepted and
ignored; any other keyword raises `SchemaError`, so a schema never relies on
something this validator would silently skip.

Standard library only. It never imports criba.
"""

import re

KEYWORDS = frozenset(
    {"type", "properties", "required", "items", "enum", "const", "minimum", "minItems", "pattern", "additionalProperties"}
)
ANNOTATIONS = frozenset({"$schema", "$id", "title", "description"})
TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})


class SchemaError(Exception):
    """The schema itself uses something outside the subset."""


class ValidationError(Exception):
    def __init__(self, path: str, message: str):
        super().__init__(f"{path or '/'}: {message}")
        self.path = path or "/"
        self.message = message


def _is_type(value, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    if isinstance(value, bool):
        return False
    if name == "integer":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if name == "number":
        return isinstance(value, (int, float))
    raise SchemaError(f"unknown type {name!r}")


def json_equal(a, b) -> bool:
    """Equality of JSON values: `true` is not `1`, `1` equals `1.0`."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str) and a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return False


def _pointer(path: str, token) -> str:
    token = str(token).replace("~", "~0").replace("/", "~1")
    return f"{path}/{token}"


def _check_schema(schema) -> None:
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise SchemaError(f"a schema must be an object or a boolean, got {type(schema).__name__}")
    unknown = sorted(set(schema) - KEYWORDS - ANNOTATIONS)
    if unknown:
        raise SchemaError(f"unsupported keywords: {', '.join(unknown)}")


def validate(schema, instance, path: str = "") -> None:
    """Raise `ValidationError` with the JSON pointer of the first error."""
    _check_schema(schema)
    if schema is True:
        return
    if schema is False:
        raise ValidationError(path, "no value is allowed here")

    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        for n in names:
            if n not in TYPES:
                raise SchemaError(f"unknown type {n!r}")
        if not any(_is_type(instance, n) for n in names):
            raise ValidationError(path, f"expected type {' or '.join(names)}, got {_type_name(instance)}")

    if "const" in schema and not json_equal(instance, schema["const"]):
        raise ValidationError(path, f"expected the constant {schema['const']!r}")

    if "enum" in schema and not any(json_equal(instance, e) for e in schema["enum"]):
        raise ValidationError(path, f"{instance!r} is not one of {schema['enum']!r}")

    if "minimum" in schema and _is_type(instance, "number") and instance < schema["minimum"]:
        raise ValidationError(path, f"{instance!r} is less than the minimum {schema['minimum']!r}")

    if "pattern" in schema and isinstance(instance, str) and re.search(schema["pattern"], instance) is None:
        raise ValidationError(path, f"{instance!r} does not match {schema['pattern']!r}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            raise ValidationError(path, f"expected at least {schema['minItems']} items, got {len(instance)}")
        if "items" in schema:
            for i, item in enumerate(instance):
                validate(schema["items"], item, _pointer(path, i))

    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                raise ValidationError(path, f"missing required property {name!r}")
        properties = schema.get("properties", {})
        for name in sorted(instance):
            if name in properties:
                validate(properties[name], instance[name], _pointer(path, name))
            elif "additionalProperties" in schema:
                additional = schema["additionalProperties"]
                if additional is False:
                    raise ValidationError(_pointer(path, name), "additional property is not allowed")
                validate(additional, instance[name], _pointer(path, name))


def _type_name(value) -> str:
    for name in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _is_type(value, name):
            return name
    return type(value).__name__

