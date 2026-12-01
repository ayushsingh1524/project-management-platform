"""Centralized authorization layer (PBAC). Import everything from here:

    from app.authorization import authorize, visible_projects
"""
from app.authorization.context import PolicyEvaluationError
from app.authorization.engine import (
    Decision,
    PolicyConfigError,
    PolicyEngine,
    authorize,
    authorize_task_update,
    get_policy_engine,
    is_allowed,
    reset_policy_engine,
)
from app.authorization.scopes import visible_project_ids, visible_projects, visible_tasks

__all__ = [
    "Decision",
    "PolicyConfigError",
    "PolicyEngine",
    "PolicyEvaluationError",
    "authorize",
    "authorize_task_update",
    "get_policy_engine",
    "is_allowed",
    "reset_policy_engine",
    "visible_project_ids",
    "visible_projects",
    "visible_tasks",
]
