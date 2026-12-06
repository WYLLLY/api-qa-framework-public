"""Request and response models for owner workflows."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema


def scalar_text(value: str) -> str:
    if "\x00" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("Text contains unsupported Unicode characters")
    return value


def nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("Text must contain a non-whitespace character")
    return scalar_text(value)


NONBLANK = {"pattern": r"^[^\x00]*[^\x00\s][^\x00]*$"}
SCALAR = {"pattern": r"^[^\x00]*$"}
Name = Annotated[
    str, Field(min_length=1, max_length=80, json_schema_extra=NONBLANK), AfterValidator(nonblank)
]
Title = Annotated[
    str, Field(min_length=1, max_length=120, json_schema_extra=NONBLANK), AfterValidator(nonblank)
]
Description = Annotated[
    str, Field(max_length=2000, json_schema_extra=SCALAR), AfterValidator(scalar_text)
]
Priority = Annotated[int, Field(strict=True, ge=1, le=5)]
Status = Literal["todo", "in_progress", "done"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class Health(Model):
    status: Literal["ok"]


class Problem(Model):
    type: str
    title: str
    status: int
    detail: str


class Login(Model):
    username: Annotated[str, Field(min_length=1, max_length=80), AfterValidator(nonblank)]
    password: Annotated[str, Field(min_length=1, max_length=128), AfterValidator(scalar_text)]


class Token(Model):
    access_token: str
    token_type: str
    expires_in: int


class UserRead(Model):
    id: UUID
    username: str


class ProjectCreate(Model):
    name: Name


class ProjectPatch(Model):
    model_config = ConfigDict(json_schema_extra={"minProperties": 1})
    name: Name | SkipJsonSchema[None] = Field(default_factory=lambda: None)

    @model_validator(mode="after")
    def require_name(self) -> Self:
        if self.name is None:
            raise ValueError("A non-null project name is required")
        return self


class ProjectRead(Model):
    id: UUID
    name: Name
    owner_id: UUID
    created_at: datetime


class MembershipInput(Model):
    role: Literal["editor", "viewer"]


class MembershipRead(Model):
    project_id: UUID
    user_id: UUID
    role: Literal["owner", "editor", "viewer"]


class TaskCreate(Model):
    title: Title
    description: Description | None = None
    priority: Priority = 3


class TaskPatch(Model):
    model_config = ConfigDict(json_schema_extra={"minProperties": 1})
    title: Title | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    description: Description | None = Field(default_factory=lambda: None)
    priority: Priority | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    status: Status | SkipJsonSchema[None] = Field(default_factory=lambda: None)

    @model_validator(mode="after")
    def require_update(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        if any(getattr(self, key) is None for key in self.model_fields_set - {"description"}):
            raise ValueError("Only description can be null")
        return self


class TaskRead(Model):
    id: UUID
    project_id: UUID
    title: Title
    description: Description | None
    priority: Priority
    status: Status
    created_at: datetime


class Page[T](Model):
    items: list[T]
    total: int
    limit: int
    offset: int


class ProjectPage(Page[ProjectRead]):
    pass


class TaskPage(Page[TaskRead]):
    pass
