"""Connector interface. Every connector supports: validate → test → discover → read."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

import pyarrow as pa


class ConnectorError(Exception):
    """Failure talking to a source. `retryable` = transient (network, timeout)."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class DataError(ConnectorError):
    """The source responded but the data is unusable — retrying will not help."""

    def __init__(self, message: str):
        super().__init__(message, retryable=False)


@dataclass
class ConfigField:
    name: str
    label: str
    type: str = "text"  # text | number | password | select | textarea | file | boolean
    required: bool = True
    secret: bool = False
    default: Any = None
    options: list[str] | None = None
    help: str | None = None
    placeholder: str | None = None
    # Only shown / required when another field has one of these values: {"field": "auth_type", "values": ["bearer"]}
    show_if: dict | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class DiscoveredObject:
    name: str
    object_type: str
    schema: list[dict]
    sample_rows: list[dict] = field(default_factory=list)
    row_estimate: int | None = None
    warnings: list[str] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    timestamp_columns: list[str] = field(default_factory=list)
    profile: list[dict] = field(default_factory=list)


@dataclass
class ReadResult:
    table: pa.Table
    quarantined: list[dict] = field(default_factory=list)  # [{"row": ..., "reason": ...}]
    watermark_max: str | None = None
    notes: list[str] = field(default_factory=list)
    # Streaming sources: called once the batch is safely committed to Bronze (e.g. commit Kafka offsets).
    # Never called when the run fails, so the same records are read again (at-least-once).
    ack: Callable[[], None] | None = None
    meta: dict = field(default_factory=dict)  # connector-specific facts about the read (e.g. Kafka offsets)


class Connector(ABC):
    type: ClassVar[str]
    label: ClassVar[str]
    category: ClassVar[str]  # files | databases | apis | streaming | storage
    description: ClassVar[str]
    modes: ClassVar[list[str]]  # full | incremental | scheduled | streaming
    maturity: ClassVar[str] = "implemented"
    fields: ClassVar[list[ConfigField]] = []
    capabilities: ClassVar[list[str]] = []

    def __init__(self, config: dict, secrets: dict | None = None):
        self.config = config or {}
        self.secrets = secrets or {}

    def with_options(self, **options: Any) -> Connector:
        """Copy of this connector with job-level options (consumer group, expected schema…) merged into config."""
        return type(self)({**self.config, **options}, self.secrets)

    def value(self, name: str, default: Any = None) -> Any:
        """Config value with the field default applied (empty strings count as unset)."""
        val = self.config.get(name)
        if val is None or (isinstance(val, str) and not val.strip()):
            f = next((f for f in self.fields if f.name == name), None)
            return f.default if f and f.default is not None else default
        return val

    def visible(self, f: ConfigField) -> bool:
        if not f.show_if:
            return True
        return self.value(f.show_if["field"]) in f.show_if["values"]

    def validate(self) -> list[dict]:
        """Return field-level errors (empty = valid). Hidden fields (see `show_if`) are not checked."""
        errors = []
        for f in self.fields:
            if not self.visible(f):
                continue
            val = self.secrets.get(f.name) if f.secret else self.config.get(f.name)
            if f.required and (val is None or (isinstance(val, str) and not val.strip())):
                errors.append({"field": f.name, "message": f"{f.label} is required"})
            if f.type == "number" and val not in (None, ""):
                try:
                    float(val)
                except (TypeError, ValueError):
                    errors.append({"field": f.name, "message": f"{f.label} must be a number"})
            if f.options and val not in (None, "") and val not in f.options:
                errors.append({"field": f.name, "message": f"{f.label} must be one of {', '.join(f.options)}"})
        return errors

    @abstractmethod
    def test(self) -> str:
        """Raise ConnectorError on failure; return a human-readable success message."""

    @abstractmethod
    def discover(self, sample_size: int = 50) -> list[DiscoveredObject]: ...

    @abstractmethod
    def read(self, object_name: str, *, watermark_column: str | None = None,
             watermark_value: str | None = None, limit: int | None = None) -> ReadResult: ...

    @classmethod
    def describe(cls) -> dict:
        return {
            "type": cls.type, "label": cls.label, "category": cls.category, "description": cls.description,
            "modes": cls.modes, "maturity": cls.maturity, "capabilities": cls.capabilities,
            "fields": [f.as_dict() for f in cls.fields],
        }
