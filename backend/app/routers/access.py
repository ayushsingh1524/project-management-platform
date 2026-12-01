"""Declarative access control for routes.

    project: Project = Depends(project_with("project:update"))

loads the project, hides it from non-members (404), then asks the PBAC engine
whether the action is allowed (403). Routers never contain permission logic.
"""
import uuid
from typing import Literal

from fastapi import Depends, Query
from sqlalchemy.orm import Session

from app.authorization import authorize
from app.core.exceptions import NotFoundError
from app.database.connection import get_db
from app.models import Project, Task, TaskPriority, TaskStatus, User
from app.routers.deps import get_current_user
from app.schemas.task import TaskListParams


def project_with(action: str = "project:view"):
    def dependency(
        project_id: uuid.UUID,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Project:
        project = db.get(Project, project_id)
        if project is None:
            raise NotFoundError()  # same response as "not a member": existence is not leaked
        authorize(current_user, "project:view", project)
        if action != "project:view":
            authorize(current_user, action, project)
        return project

    return dependency


def task_with(action: str = "task:view"):
    def dependency(
        task_id: uuid.UUID,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> Task:
        task = db.get(Task, task_id)
        if task is None:
            raise NotFoundError()
        authorize(current_user, "task:view", task)
        if action != "task:view":
            authorize(current_user, action, task)
        return task

    return dependency


def get_task_list_params(
    search: str | None = Query(None, max_length=100, description="Matches title or description"),
    status: TaskStatus | None = Query(None),
    priority: TaskPriority | None = Query(None),
    assignee_id: uuid.UUID | None = Query(None),
    assigned_to_me: bool = Query(False),
    sort_by: Literal["created_at", "updated_at", "due_date", "priority", "status", "title"] = "created_at",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
) -> TaskListParams:
    return TaskListParams(
        search=search, status=status, priority=priority, assignee_id=assignee_id,
        assigned_to_me=assigned_to_me, sort_by=sort_by, order=order, page=page, limit=limit,
    )
