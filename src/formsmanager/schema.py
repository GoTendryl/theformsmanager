"""Data shared by every stage. The form schema is saved as JSON and is meant to be hand-edited."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 1

# x0, y0, x1, y1 as fractions of the page as displayed, origin at the top left.
BBox = tuple[float, float, float, float]
Kind = Literal["text", "checkbox", "signature"]
ValueType = Literal["text", "date", "number", "email", "phone", "ssn", "ein"]


class _Strict(BaseModel):
    # Schemas are edited by hand, so a misspelled key should be an error.
    model_config = ConfigDict(extra="forbid")


class FormField(_Strict):
    id: str
    page: int = Field(ge=0, description="Zero-based page index")
    bbox: BBox
    kind: Kind
    value_type: ValueType = "text"
    label: str = ""
    key: str = Field(default="", description="Readable name, unique in the form, for programs")
    context: str = Field(default="", description="Whose block this is in, such as 'Buyer 2'")
    continues: str | None = Field(default=None, description="First line of a multi-line blank")
    group_id: str | None = None
    required: bool = False
    confidence: float = Field(default=1.0, ge=0, le=1, description="Is there a field here?")
    label_confidence: float = Field(default=1.0, ge=0, le=1, description="Is the label right?")
    source: Literal["native", "detected", "manual"] = "manual"
    native_name: str | None = None
    native_state: str | None = Field(default=None, description="Checkbox 'on' value in the PDF")
    options: list[str] = []
    max_length: int | None = None
    cells: list[tuple[float, float]] = Field(
        default=[], description="Left and right edges of one-character boxes"
    )

    @model_validator(mode="after")
    def _check_bbox(self):
        x0, y0, x1, y1 = self.bbox
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError(f"field {self.id}: bbox must be 0 <= x0 < x1 <= 1, 0 <= y0 < y1 <= 1")
        return self


class Group(_Strict):
    """Checkboxes that answer one question."""

    id: str
    label: str = ""
    key: str = ""
    exclusive: bool = Field(default=False, description="Only one box may be ticked")
    label_confidence: float = Field(default=1.0, ge=0, le=1)


class Form(_Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    source_name: str
    source_sha256: str
    page_count: int
    fields: list[FormField] = []
    groups: list[Group] = []

    @model_validator(mode="after")
    def _check_references(self):
        ids = [f.id for f in self.fields] + [g.id for g in self.groups]
        duplicates = {i for i in ids if ids.count(i) > 1}
        if duplicates:
            raise ValueError(f"duplicate ids: {sorted(duplicates)}")
        keys = [x.key for x in (*self.fields, *self.groups) if x.key]
        if len(keys) != len(set(keys)):
            raise ValueError(f"duplicate keys: {sorted({k for k in keys if keys.count(k) > 1})}")
        groups = {g.id for g in self.groups}
        fields = {f.id for f in self.fields}
        for f in self.fields:
            if f.continues is not None and f.continues not in fields:
                raise ValueError(f"field {f.id}: continues unknown field {f.continues}")
            if f.page >= self.page_count:
                raise ValueError(f"field {f.id}: page {f.page} is past the end of the form")
            if f.group_id is not None and f.group_id not in groups:
                raise ValueError(f"field {f.id}: unknown group {f.group_id}")
            if f.group_id is not None and f.kind != "checkbox":
                raise ValueError(f"field {f.id}: only checkboxes can belong to a group")
        return self

    def members(self, group_id: str) -> list[FormField]:
        return [f for f in self.fields if f.group_id == group_id]

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> Form:
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))
