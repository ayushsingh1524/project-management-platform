"""Query scopes: the list-endpoint counterpart of the 'view' policies.

authorize() checks ONE object. Listing, searching and dashboard statistics must
never load other people's rows in the first place, so they start from these
scopes. A test asserts that the scopes agree with project:view / task:view.
"""
from sqlalchemy import Select, select

from app.models import Project, ProjectMember, Task


def visible_project_ids(user):
    """Subquery of project ids the user is a member of."""
    return select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)


def visible_projects(user) -> Select:
    return select(Project).where(Project.id.in_(visible_project_ids(user)))


def visible_tasks(user) -> Select:
    return select(Task).where(Task.project_id.in_(visible_project_ids(user)))
