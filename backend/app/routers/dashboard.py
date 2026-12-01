from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models import User
from app.routers.deps import get_current_user
from app.schemas.common import ApiResponse
from app.schemas.task import DashboardStats
from app.services import task_service

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/stats", response_model=ApiResponse[DashboardStats])
def stats(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return ApiResponse[DashboardStats](data=task_service.dashboard_stats(db, current_user))
