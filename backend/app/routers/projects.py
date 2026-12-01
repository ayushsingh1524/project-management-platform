"""Projects, members and project-scoped tasks. Thin: access via dependencies, logic in services."""
import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.authorization import authorize
from app.database.connection import get_db
from app.models import Project, User
from app.routers.access import get_task_list_params, project_with
from app.routers.deps import get_current_user
from app.schemas.common import ApiResponse
from app.schemas.pagination import Page, make_page
from app.schemas.project import (
    AddMemberRequest,
    MemberOut,
    ProjectCreate,
    ProjectDetailOut,
    ProjectOut,
    ProjectUpdate,
)
from app.schemas.task import TaskCreate, TaskListParams, TaskOut
from app.services import project_service, task_service

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.post("", response_model=ApiResponse[ProjectDetailOut], status_code=201)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    authorize(current_user, "project:create")
    project = project_service.create_project(db, current_user, payload)
    return ApiResponse[ProjectDetailOut](
        message="Project created", data=project_service.project_detail(db, project)
    )


@router.get("", response_model=ApiResponse[Page[ProjectOut]])
def list_projects(
    search: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    items, total = project_service.list_projects(db, current_user, search=search, page=page, limit=limit)
    return ApiResponse[Page[ProjectOut]](data=make_page(items, total, page, limit))


@router.get("/{project_id}", response_model=ApiResponse[ProjectDetailOut])
def get_project(project: Project = Depends(project_with("project:view")), db: Session = Depends(get_db)):
    return ApiResponse[ProjectDetailOut](data=project_service.project_detail(db, project))


@router.put("/{project_id}", response_model=ApiResponse[ProjectDetailOut])
@router.patch("/{project_id}", response_model=ApiResponse[ProjectDetailOut])
def update_project(
    payload: ProjectUpdate,
    project: Project = Depends(project_with("project:update")),
    db: Session = Depends(get_db),
):
    project = project_service.update_project(db, project, payload.model_dump(exclude_unset=True))
    return ApiResponse[ProjectDetailOut](
        message="Project updated", data=project_service.project_detail(db, project)
    )


@router.delete("/{project_id}", status_code=204)
def delete_project(project: Project = Depends(project_with("project:delete")), db: Session = Depends(get_db)):
    project_service.delete_project(db, project)
    return Response(status_code=204)


# ------------------------------------------------------------------ members
@router.get("/{project_id}/members", response_model=ApiResponse[list[MemberOut]])
def list_members(project: Project = Depends(project_with("project:view")), db: Session = Depends(get_db)):
    return ApiResponse[list[MemberOut]](data=project_service.list_members(db, project))


@router.post("/{project_id}/members", response_model=ApiResponse[MemberOut], status_code=201)
def add_member(
    payload: AddMemberRequest,
    project: Project = Depends(project_with("project:manage_members")),
    db: Session = Depends(get_db),
):
    return ApiResponse[MemberOut](
        message="Member added", data=project_service.add_member(db, project, payload)
    )


@router.delete("/{project_id}/members/{user_id}", status_code=204)
def remove_member(
    user_id: uuid.UUID,
    project: Project = Depends(project_with("project:manage_members")),
    db: Session = Depends(get_db),
):
    project_service.remove_member(db, project, user_id)
    return Response(status_code=204)


# -------------------------------------------------------------------- tasks
@router.post("/{project_id}/tasks", response_model=ApiResponse[TaskOut], status_code=201)
def create_task(
    payload: TaskCreate,
    project: Project = Depends(project_with("task:create")),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = task_service.create_task(db, current_user, project, payload)
    return ApiResponse[TaskOut](message="Task created", data=task_service.to_task_out(db, [task])[0])


@router.get("/{project_id}/tasks", response_model=ApiResponse[Page[TaskOut]])
def list_project_tasks(
    project: Project = Depends(project_with("project:view")),
    params: TaskListParams = Depends(get_task_list_params),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tasks, total = task_service.list_tasks(db, current_user, params, project_id=project.id)
    return ApiResponse[Page[TaskOut]](
        data=make_page(task_service.to_task_out(db, tasks), total, params.page, params.limit)
    )
