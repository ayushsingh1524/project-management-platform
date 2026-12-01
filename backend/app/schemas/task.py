import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.enums import MEDIUM
from app.models import TaskPriority, TaskStatus


class UserBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: str


def _clean_title(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Title must not be blank")
    return value


class TaskCreate(BaseModel):
    """New tasks always start as Todo, so `status` is not accepted here."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    assignee_id: uuid.UUID | None = None
    priority: TaskPriority = MEDIUM
    due_date: date | None = None

    _strip = field_validator("title")(_clean_title)


class TaskUpdate(BaseModel):
    """Partial update: only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    assignee_id: uuid.UUID | None = None
    priority: TaskPriority | None = None
    status: TaskStatus | None = None
    due_date: date | None = None

    @field_validator("title")
    @classmethod
    def _strip(cls, value):
        return None if value is None else _clean_title(value)

    @model_validator(mode="after")
    def _validate(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update")
        for field in ("title", "priority", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TaskOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    description: str | None
    priority: TaskPriority
    status: TaskStatus
    due_date: date | None
    assignee: UserBrief | None
    created_by: UserBrief | None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class TaskListParams:
    search: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    assignee_id: uuid.UUID | None = None
    assigned_to_me: bool = False
    sort_by: Literal["created_at", "updated_at", "due_date", "priority", "status", "title"] = "created_at"
    order: Literal["asc", "desc"] = "desc"
    page: int = 1
    limit: int = 10


class DashboardStats(BaseModel):
    total_projects: int
    active_projects: int
    total_tasks: int
    completed_tasks: int
    pending_tasks: int
    overdue_tasks: int
    assigned_to_me: int
