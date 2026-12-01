"""Cross-project task listing and single-task operations."""
import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.authorization import authorize, authorize_task_update
from app.database.connection import get_db
from app.models import Task, User
from app.routers.access import get_task_list_params, task_with
from app.routers.deps import get_current_user
from app.schemas.common import ApiResponse
from app.schemas.pagination import Page, make_page
from app.schemas.task import TaskListParams, TaskOut, TaskUpdate
from app.services import task_service

router = APIRouter(prefix="/tasks", tags=["Tasks"])


@router.get("", response_model=ApiResponse[Page[TaskOut]])
def list_tasks(
    project_id: uuid.UUID | None = Query(None, description="Only tasks of this project"),
    params: TaskListParams = Depends(get_task_list_params),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tasks, total = task_service.list_tasks(db, current_user, params, project_id=project_id)
    return ApiResponse[Page[TaskOut]](
        data=make_page(task_service.to_task_out(db, tasks), total, params.page, params.limit)
    )


@router.get("/{task_id}", response_model=ApiResponse[TaskOut])
def get_task(task: Task = Depends(task_with("task:view")), db: Session = Depends(get_db)):
    return ApiResponse[TaskOut](data=task_service.to_task_out(db, [task])[0])


@router.put("/{task_id}", response_model=ApiResponse[TaskOut])
@router.patch("/{task_id}", response_model=ApiResponse[TaskOut])
def update_task(
    payload: TaskUpdate,
    task: Task = Depends(task_with("task:view")),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    changes = payload.model_dump(exclude_unset=True)
    authorize_task_update(current_user, task, changes)  # task:update + task:complete
    task = task_service.update_task(db, task, changes)
    return ApiResponse[TaskOut](message="Task updated", data=task_service.to_task_out(db, [task])[0])


@router.delete("/{task_id}", status_code=204)
def delete_task(task: Task = Depends(task_with("task:delete")), db: Session = Depends(get_db)):
    task_service.delete_task(db, task)
    return Response(status_code=204)
