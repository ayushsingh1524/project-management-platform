"""Domain errors. They carry their own machine-readable `code` for the frontend."""
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError


class InvalidAssigneeError(BadRequestError):
    code = "invalid_assignee"
    message = "Assignee must be a member of the project"


class CannotRemoveOwnerError(BadRequestError):
    code = "cannot_remove_owner"
    message = "The project owner cannot be removed from the project"


class AlreadyMemberError(ConflictError):
    code = "already_member"
    message = "User is already a member of this project"


class UserNotFoundError(NotFoundError):
    code = "user_not_found"
    message = "No user found with that email"


class MemberNotFoundError(NotFoundError):
    code = "member_not_found"
    message = "User is not a member of this project"
