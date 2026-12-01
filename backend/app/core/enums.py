"""Resolves the task enum members once, whatever naming the model enums use."""
from app.models import TaskPriority, TaskStatus


def _member(enum_cls, label: str):
    def slug(text) -> str:
        return "".join(ch for ch in str(text).lower() if ch.isalnum())

    for member in enum_cls:
        if slug(member.name) == slug(label) or (
            isinstance(member.value, str) and slug(member.value) == slug(label)
        ):
            return member
    raise LookupError(f"{enum_cls.__name__} has no member matching '{label}'")


TODO = _member(TaskStatus, "Todo")
IN_PROGRESS = _member(TaskStatus, "In Progress")
COMPLETED = _member(TaskStatus, "Completed")
MEDIUM = _member(TaskPriority, "Medium")
