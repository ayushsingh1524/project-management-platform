"""Project and membership business logic. Access decisions are made before these run."""
import logging
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.authorization import visible_projects
from app.models import Project, ProjectMember, Task, User
from app.schemas.project import (
    AddMemberRequest,
    MemberOut,
    ProjectCreate,
    ProjectDetailOut,
    ProjectOut,
)
from app.services import errors

logger = logging.getLogger(__name__)


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def create_project(db: Session, owner: User, data: ProjectCreate) -> Project:
    project = Project(name=data.name, description=data.description, owner_id=owner.id)
    db.add(project)
    db.flush()
    # The owner is also a member, so "is member" is the only visibility rule.
    db.add(ProjectMember(project_id=project.id, user_id=owner.id))
    db.commit()
    db.refresh(project)
    logger.info("Project %s created by %s", project.id, owner.id)
    return project


def update_project(db: Session, project: Project, changes: dict) -> Project:
    for field, value in changes.items():
        setattr(project, field, value)
    db.commit()
    db.refresh(project)
    return project


def delete_project(db: Session, project: Project) -> None:
    # Explicit deletes keep this correct on every database, not only where FK cascades run.
    db.execute(delete(Task).where(Task.project_id == project.id))
    db.execute(delete(ProjectMember).where(ProjectMember.project_id == project.id))
    db.delete(project)
    db.commit()
    logger.info("Project %s deleted", project.id)


# ------------------------------------------------------------------- reads
def _counts_for(db: Session, project_id: UUID) -> tuple[int, int]:
    members = db.scalar(
        select(func.count()).select_from(ProjectMember).where(ProjectMember.project_id == project_id)
    )
    tasks = db.scalar(select(func.count()).select_from(Task).where(Task.project_id == project_id))
    return members or 0, tasks or 0


def list_members(db: Session, project: Project) -> list[MemberOut]:
    rows = db.execute(
        select(ProjectMember, User)
        .join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.project_id == project.id)
        .order_by(ProjectMember.joined_at, User.name)
    ).all()
    return [
        MemberOut(
            user_id=user.id,
            name=user.name,
            email=user.email,
            joined_at=member.joined_at,
            is_owner=user.id == project.owner_id,
        )
        for member, user in rows
    ]


def project_detail(db: Session, project: Project) -> ProjectDetailOut:
    member_count, task_count = _counts_for(db, project.id)
    return ProjectDetailOut(
        id=project.id,
        name=project.name,
        description=project.description,
        owner_id=project.owner_id,
        created_at=project.created_at,
        updated_at=project.updated_at,
        member_count=member_count,
        task_count=task_count,
        members=list_members(db, project),
    )


def list_projects(
    db: Session, user: User, *, search: str | None, page: int, limit: int
) -> tuple[list[ProjectOut], int]:
    base = visible_projects(user)  # only projects the user belongs to
    if search and search.strip():
        pattern = f"%{escape_like(search.strip())}%"
        base = base.where(
            or_(Project.name.ilike(pattern, escape="\\"), Project.description.ilike(pattern, escape="\\"))
        )

    total = db.scalar(select(func.count()).select_from(base.order_by(None).subquery())) or 0

    member_count = (
        select(func.count(ProjectMember.id))
        .where(ProjectMember.project_id == Project.id)
        .correlate(Project)
        .scalar_subquery()
    )
    task_count = (
        select(func.count(Task.id)).where(Task.project_id == Project.id).correlate(Project).scalar_subquery()
    )
    stmt = (
        base.add_columns(member_count, task_count)
        .order_by(Project.created_at.desc(), Project.id)
        .limit(limit)
        .offset((page - 1) * limit)
    )
    items = [
        ProjectOut(
            id=p.id, name=p.name, description=p.description, owner_id=p.owner_id,
            created_at=p.created_at, updated_at=p.updated_at,
            member_count=mc or 0, task_count=tc or 0,
        )
        for p, mc, tc in db.execute(stmt).all()
    ]
    return items, total


# ----------------------------------------------------------------- members
def add_member(db: Session, project: Project, data: AddMemberRequest) -> MemberOut:
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    if user is None:
        raise errors.UserNotFoundError()
    already = db.scalar(
        select(ProjectMember.id).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    )
    if already:
        raise errors.AlreadyMemberError()

    member = ProjectMember(project_id=project.id, user_id=user.id)
    db.add(member)
    try:
        db.commit()
    except IntegrityError:  # unique(project_id, user_id) caught a race
        db.rollback()
        raise errors.AlreadyMemberError()
    db.refresh(member)
    return MemberOut(
        user_id=user.id, name=user.name, email=user.email,
        joined_at=member.joined_at, is_owner=user.id == project.owner_id,
    )


def remove_member(db: Session, project: Project, user_id: UUID) -> None:
    if user_id == project.owner_id:
        raise errors.CannotRemoveOwnerError()
    member = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user_id
        )
    )
    if member is None:
        raise errors.MemberNotFoundError()

    # Tasks assigned to the removed user become unassigned instead of orphaned.
    db.execute(
        update(Task)
        .where(Task.project_id == project.id, Task.assignee_id == user_id)
        .values(assignee_id=None)
    )
    db.delete(member)
    db.commit()
    logger.info("User %s removed from project %s", user_id, project.id)
