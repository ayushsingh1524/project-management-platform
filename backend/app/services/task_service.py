"""Task business logic: validation, search, filtering, pagination, dashboard stats."""
import logging
from datetime import date
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.authorization import visible_project_ids, visible_projects, visible_tasks
from app.core.enums import COMPLETED, TODO
from app.models import Project, ProjectMember, Task, User
from app.schemas.task import DashboardStats, TaskCreate, TaskListParams, TaskOut, UserBrief
from app.services import errors
from app.services.project_service import escape_like

logger = logging.getLogger(__name__)

SORT_COLUMNS = {
    "created_at": Task.created_at,
    "updated_at": Task.updated_at,
    "due_date": Task.due_date,
    "priority": Task.priority,
    "status": Task.status,
    "title": Task.title,
}


def _ensure_member(db: Session, project_id: UUID, user_id: UUID | None) -> None:
    """Business rule: an assignee must belong to the project (not an access decision)."""
    if user_id is None:
        return
    is_member = db.scalar(
        select(ProjectMember.id).where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
        )
    )
    if not is_member:
        raise errors.InvalidAssigneeError()


def create_task(db: Session, creator: User, project: Project, data: TaskCreate) -> Task:
    _ensure_member(db, project.id, data.assignee_id)
    task = Task(
        project_id=project.id,
        title=data.title,
        description=data.description,
        created_by=creator.id,
        assignee_id=data.assignee_id,
        priority=data.priority,
        status=TODO,
        due_date=data.due_date,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    logger.info("Task %s created in project %s", task.id, project.id)
    return task


def update_task(db: Session, task: Task, changes: dict) -> Task:
    if "assignee_id" in changes:
        _ensure_member(db, task.project_id, changes["assignee_id"])
    for field, value in changes.items():
        setattr(task, field, value)
    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task: Task) -> None:
    db.delete(task)
    db.commit()
    logger.info("Task %s deleted", task.id)


def to_task_out(db: Session, tasks: list[Task]) -> list[TaskOut]:
    """Serialize tasks with creator/assignee names using one extra query."""
    user_ids = {t.created_by for t in tasks} | {t.assignee_id for t in tasks if t.assignee_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
    )

    def brief(user_id):
        user = users.get(user_id)
        return UserBrief.model_validate(user) if user else None

    return [
        TaskOut(
            id=t.id, project_id=t.project_id, title=t.title, description=t.description,
            priority=t.priority, status=t.status, due_date=t.due_date,
            assignee=brief(t.assignee_id), created_by=brief(t.created_by),
            created_at=t.created_at, updated_at=t.updated_at,
        )
        for t in tasks
    ]


def list_tasks(
    db: Session, user: User, params: TaskListParams, project_id: UUID | None = None
) -> tuple[list[Task], int]:
    stmt = visible_tasks(user)  # never touches projects the user is not a member of
    if project_id is not None:
        stmt = stmt.where(Task.project_id == project_id)
    if params.search and params.search.strip():
        pattern = f"%{escape_like(params.search.strip())}%"
        stmt = stmt.where(
            or_(Task.title.ilike(pattern, escape="\\"), Task.description.ilike(pattern, escape="\\"))
        )
    if params.status is not None:
        stmt = stmt.where(Task.status == params.status)
    if params.priority is not None:
        stmt = stmt.where(Task.priority == params.priority)
    if params.assigned_to_me:
        stmt = stmt.where(Task.assignee_id == user.id)
    elif params.assignee_id is not None:
        stmt = stmt.where(Task.assignee_id == params.assignee_id)

    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0

    column = SORT_COLUMNS[params.sort_by]
    ordering = column.asc() if params.order == "asc" else column.desc()
    stmt = (
        stmt.order_by(ordering.nulls_last(), Task.id)
        .limit(params.limit)
        .offset((params.page - 1) * params.limit)
    )
    return list(db.scalars(stmt)), total


def dashboard_stats(db: Session, user: User) -> DashboardStats:
    project_ids = visible_project_ids(user)
    tasks_in_scope = Task.project_id.in_(project_ids)
    not_completed = Task.status != COMPLETED

    def count(*conditions) -> int:
        return db.scalar(select(func.count()).select_from(Task).where(tasks_in_scope, *conditions)) or 0

    total_projects = db.scalar(
        select(func.count()).select_from(visible_projects(user).subquery())
    ) or 0
    # Active project = has at least one task that is not Completed.
    active_projects = db.scalar(
        select(func.count(func.distinct(Task.project_id))).where(tasks_in_scope, not_completed)
    ) or 0

    total_tasks = count()
    completed = count(Task.status == COMPLETED)
    return DashboardStats(
        total_projects=total_projects,
        active_projects=active_projects,
        total_tasks=total_tasks,
        completed_tasks=completed,
        pending_tasks=total_tasks - completed,
        overdue_tasks=count(not_completed, Task.due_date.is_not(None), Task.due_date < date.today()),
        assigned_to_me=count(not_completed, Task.assignee_id == user.id),
    )
