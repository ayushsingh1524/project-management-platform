"""Centralized PBAC engine: authorize(user, action, resource).

Policies are data (policies.yaml). The engine loads and validates them once,
then evaluates them against a PolicyContext. Deny by default, fail closed.
"""
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import yaml

from app.authorization.context import (
    ROOTS,
    PolicyContext,
    PolicyEvaluationError,
    values_equal,
)
from app.core.exceptions import ForbiddenError, NotFoundError

logger = logging.getLogger("app.authorization")

DEFAULT_POLICY_FILE = Path(__file__).with_name("policies.yaml")


class PolicyConfigError(Exception):
    """The policy file is invalid. Raised at load time so mistakes surface at startup."""


# ------------------------------------------------------------------- operators
def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


# name -> (function(left, right), needs_operand)
OPERATORS: dict[str, tuple[Callable[[Any, Any], bool], bool]] = {
    # Comparisons with None are false, so a missing value never grants access.
    "eq": (lambda l, r: l is not None and r is not None and values_equal(l, r), True),
    "ne": (lambda l, r: l is not None and r is not None and not values_equal(l, r), True),
    "in": (lambda l, r: l is not None and any(values_equal(l, item) for item in r), True),
    "not_in": (lambda l, r: l is not None and not any(values_equal(l, i) for i in r), True),
    "is_null": (lambda l, _: l is None, False),
    "is_not_null": (lambda l, _: l is not None, False),
    "is_true": (lambda l, _: l is True, False),
    "is_false": (lambda l, _: l is False, False),
    "is_not_blank": (lambda l, _: not _blank(l), False),
}


# --------------------------------------------------------------------- models
@dataclass(frozen=True)
class Policy:
    action: str
    description: str
    rule: Any  # True or a rule node (dict)
    when: Any = None
    deny_as: str = "forbidden"  # "forbidden" -> 403, "not_found" -> 404


@dataclass(frozen=True)
class Decision:
    allowed: bool
    action: str
    reason: str
    applicable: bool = True


# ------------------------------------------------------------------ validation
def _validate_node(node: Any, where: str) -> None:
    if node is True:
        return
    if not isinstance(node, dict):
        raise PolicyConfigError(f"{where}: rule must be true or a mapping, got {node!r}")

    if "attr" in node:
        extra = set(node) - {"attr", "op", "ref", "value"}
        if extra:
            raise PolicyConfigError(f"{where}: unknown keys {sorted(extra)}")
        op = node.get("op")
        if op not in OPERATORS:
            raise PolicyConfigError(f"{where}: unknown operator {op!r}")
        _validate_path(node["attr"], where)
        needs_operand = OPERATORS[op][1]
        has_ref, has_value = "ref" in node, "value" in node
        if needs_operand and has_ref == has_value:
            raise PolicyConfigError(f"{where}: operator '{op}' needs exactly one of ref/value")
        if not needs_operand and (has_ref or has_value):
            raise PolicyConfigError(f"{where}: operator '{op}' takes no ref/value")
        if has_ref:
            _validate_path(node["ref"], where)
        if op in ("in", "not_in") and not isinstance(node.get("value"), list):
            raise PolicyConfigError(f"{where}: operator '{op}' needs a list value")
        return

    keys = set(node)
    if len(keys) != 1 or keys.isdisjoint({"all", "any", "not"}):
        raise PolicyConfigError(f"{where}: node must be a leaf or exactly one of all/any/not")
    key = next(iter(keys))
    if key == "not":
        _validate_node(node["not"], f"{where}.not")
    else:
        children = node[key]
        if not isinstance(children, list) or not children:
            raise PolicyConfigError(f"{where}.{key}: must be a non-empty list")
        for index, child in enumerate(children):
            _validate_node(child, f"{where}.{key}[{index}]")


def _validate_path(path: Any, where: str) -> None:
    if not isinstance(path, str) or path.split(".")[0] not in ROOTS:
        raise PolicyConfigError(f"{where}: bad path {path!r}; must start with one of {sorted(ROOTS)}")


# ---------------------------------------------------------------------- engine
class PolicyEngine:
    def __init__(self, policies: dict[str, Policy]) -> None:
        self._policies = policies

    # -- loading
    @classmethod
    def from_dict(cls, data: Any) -> "PolicyEngine":
        if not isinstance(data, dict) or not isinstance(data.get("policies"), dict):
            raise PolicyConfigError("Policy file must contain a 'policies' mapping")
        policies: dict[str, Policy] = {}
        for action, body in data["policies"].items():
            where = f"policy '{action}'"
            if not isinstance(body, dict) or "rule" not in body:
                raise PolicyConfigError(f"{where}: needs a 'rule'")
            unknown = set(body) - {"description", "rule", "when", "deny_as"}
            if unknown:
                raise PolicyConfigError(f"{where}: unknown keys {sorted(unknown)}")
            deny_as = body.get("deny_as", "forbidden")
            if deny_as not in ("forbidden", "not_found"):
                raise PolicyConfigError(f"{where}: deny_as must be 'forbidden' or 'not_found'")
            _validate_node(body["rule"], f"{where}.rule")
            if body.get("when") is not None:
                _validate_node(body["when"], f"{where}.when")
            policies[action] = Policy(
                action=action,
                description=str(body.get("description", "")).strip(),
                rule=body["rule"],
                when=body.get("when"),
                deny_as=deny_as,
            )
        return cls(policies)

    @classmethod
    def from_file(cls, path: str | Path) -> "PolicyEngine":
        try:
            with open(path, encoding="utf-8") as handle:
                data = yaml.safe_load(handle)
        except (OSError, yaml.YAMLError) as exc:
            raise PolicyConfigError(f"Cannot read policy file {path}: {exc}") from exc
        return cls.from_dict(data)

    @property
    def actions(self) -> list[str]:
        return sorted(self._policies)

    # -- evaluation
    def _eval(self, node: Any, ctx: PolicyContext) -> bool:
        if node is True:
            return True
        if "attr" in node:
            func, needs_operand = OPERATORS[node["op"]]
            left = ctx.resolve(node["attr"])
            right = None
            if needs_operand:
                right = ctx.resolve(node["ref"]) if "ref" in node else node["value"]
            return bool(func(left, right))
        if "all" in node:
            return all(self._eval(child, ctx) for child in node["all"])
        if "any" in node:
            return any(self._eval(child, ctx) for child in node["any"])
        return not self._eval(node["not"], ctx)

    def evaluate(
        self,
        user: Any,
        action: str,
        resource: Any = None,
        *,
        changes: dict[str, Any] | None = None,
        session: Any = None,
    ) -> Decision:
        policy = self._policies.get(action)
        if policy is None:
            return Decision(False, action, f"No policy defined for '{action}' (deny by default)")

        ctx = PolicyContext(user, resource, session, changes)
        if policy.when is not None and not self._eval(policy.when, ctx):
            return Decision(True, action, "Policy not applicable", applicable=False)
        if self._eval(policy.rule, ctx):
            return Decision(True, action, "Allowed")
        return Decision(False, action, policy.description or f"Denied by policy '{action}'")

    def authorize(
        self,
        user: Any,
        action: str,
        resource: Any = None,
        *,
        changes: dict[str, Any] | None = None,
        session: Any = None,
    ) -> Decision:
        """Raise NotFoundError / ForbiddenError when denied; return the Decision if allowed."""
        decision = self.evaluate(user, action, resource, changes=changes, session=session)
        user_id = getattr(user, "id", None)
        if decision.allowed:
            logger.debug("ALLOW user=%s action=%s", user_id, action)
            return decision

        logger.warning("DENY user=%s action=%s reason=%s", user_id, action, decision.reason)
        policy = self._policies.get(action)
        if policy is not None and policy.deny_as == "not_found":
            raise NotFoundError("Resource not found")
        raise ForbiddenError(decision.reason)


# ------------------------------------------------------------- module-level API
@lru_cache(maxsize=1)
def get_policy_engine() -> PolicyEngine:
    path = os.getenv("POLICY_FILE") or DEFAULT_POLICY_FILE
    engine = PolicyEngine.from_file(path)
    logger.info("Loaded %d policies from %s", len(engine.actions), path)
    return engine


def reset_policy_engine() -> None:
    get_policy_engine.cache_clear()


def authorize(user: Any, action: str, resource: Any = None, *, changes=None, session=None):
    """The single entry point used by the rest of the application."""
    return get_policy_engine().authorize(user, action, resource, changes=changes, session=session)


def is_allowed(user: Any, action: str, resource: Any = None, *, changes=None, session=None) -> bool:
    return get_policy_engine().evaluate(
        user, action, resource, changes=changes, session=session
    ).allowed


def authorize_task_update(user: Any, task: Any, changes: dict[str, Any] | None = None) -> None:
    """Updating a task needs task:update AND task:complete (the latter only applies
    when the task would end up Completed; that condition lives in policies.yaml)."""
    authorize(user, "task:update", task)
    authorize(user, "task:complete", task, changes=changes)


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
]
