"""Collects every router. Add new routers here and nowhere else."""
from fastapi import APIRouter

from app.routers import auth, dashboard, projects, tasks

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(projects.router)
api_router.include_router(tasks.router)
api_router.include_router(dashboard.router)
