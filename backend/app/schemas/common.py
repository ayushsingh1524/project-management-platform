from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """Standard success envelope used by every endpoint."""

    success: bool = True
    message: str = "OK"
    data: T | None = None
