"""Builds the facts a policy can look at (user, resource, project, proposed, context)."""
from enum import Enum
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, object_session

from app.models import Project, ProjectMember

ROOTS = {"user", "resource", "project", "proposed", "context"}
COMPUTED = {"is_project_member"}


class PolicyEvaluationError(Exception):
    """A policy referenced something that does not exist. Fails closed (never allows)."""


class ProposedView:
    """Read-only view of a resource with requested changes layered on top."""

    def __init__(self, resource: Any, changes: dict[str, Any] | None) -> None:
        self._resource = resource
        self._changes = changes or {}

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._changes:
            return self._changes[name]
        return getattr(self._resource, name)


class PolicyContext:
    def __init__(self, user: Any, resource: Any, session: Session | None, changes: dict | None):
        self.user = user
        self.resource = resource
        self.session = (
            session
            or (object_session(resource) if resource is not None else None)
            or (object_session(user) if user is not None else None)
        )
        self.proposed = ProposedView(resource, changes) if resource is not None else None
        self._project: Project | None = None
        self._project_loaded = False
        self._computed: dict[str, Any] = {}

    # ------------------------------------------------------------------ project
    @property
    def project(self) -> Project | None:
        if not self._project_loaded:
            self._project_loaded = True
            if isinstance(self.resource, Project):
                self._project = self.resource
            else:
                project_id = getattr(self.resource, "project_id", None)
                if project_id is not None:
                    self._project = self._require_session().get(Project, project_id)
        return self._project

    def _require_session(self) -> Session:
        if self.session is None:
            raise PolicyEvaluationError("No database session available to evaluate policy")
        return self.session

    # ----------------------------------------------------------------- computed
    def _compute(self, name: str) -> Any:
        if name not in COMPUTED:
            raise PolicyEvaluationError(f"Unknown context attribute 'context.{name}'")
        if name not in self._computed:
            if name == "is_project_member":
                project = self.project
                if project is None or self.user is None:
                    self._computed[name] = False
                else:
                    query = select(
                        exists().where(
                            ProjectMember.project_id == project.id,
                            ProjectMember.user_id == self.user.id,
                        )
                    )
                    self._computed[name] = bool(self._require_session().scalar(query))
        return self._computed[name]

    # ------------------------------------------------------------------ resolve
    def resolve(self, path: str) -> Any:
        root, *rest = path.split(".")
        if root not in ROOTS:
            raise PolicyEvaluationError(f"Unknown root '{root}' in '{path}'")
        if root == "context":
            if len(rest) != 1:
                raise PolicyEvaluationError(f"Invalid context path '{path}'")
            return self._compute(rest[0])

        value: Any = getattr(self, root)
        for part in rest:
            if value is None:
                return None  # null-safe: missing parents resolve to None
            if part.startswith("_"):
                raise PolicyEvaluationError(f"Access to '{part}' is not allowed")
            try:
                value = getattr(value, part)
            except AttributeError:
                raise PolicyEvaluationError(f"'{path}' does not exist") from None
        return value


# ---------------------------------------------------------------------- compare
def _slug(text: str) -> str:
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def _forms(value: Any) -> set:
    """Enums match by value or name, ignoring case, spaces and underscores."""
    if isinstance(value, Enum):
        forms = {_slug(value.name)}
        if isinstance(value.value, str):
            forms.add(_slug(value.value))
        return forms
    if isinstance(value, str):
        return {_slug(value)}
    return {value}


def values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, Enum) or isinstance(right, Enum):
        return bool(_forms(left) & _forms(right))
    return left == right
