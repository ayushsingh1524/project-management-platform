"""PBAC tests: every mandatory policy has at least one allow and one deny case."""
from datetime import date
from enum import Enum

import pytest

from app.authorization import (
    PolicyConfigError,
    PolicyEngine,
    PolicyEvaluationError,
    authorize,
    authorize_task_update,
    get_policy_engine,
    is_allowed,
    visible_projects,
    visible_tasks,
)
from app.authorization.context import values_equal
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models import Project, ProjectMember, Task, TaskPriority, TaskStatus, User


def pick(enum_cls, label):
    """Find an enum member by value or name, whatever the exact naming used."""
    slug = lambda s: "".join(c for c in str(s).lower() if c.isalnum())
    for member in enum_cls:
        if slug(member.name) == slug(label) or slug(member.value) == slug(label):
            return member
    raise LookupError(label)


TODO, IN_PROGRESS, COMPLETED = (pick(TaskStatus, s) for s in ("Todo", "In Progress", "Completed"))
MEDIUM = pick(TaskPriority, "Medium")


def make_user(db, name):
    user = User(name=name, email=f"{name.lower()}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    return user


def make_task(db, project, creator, assignee=None, status=TODO, **overrides):
    values = dict(
        project_id=project.id, title="Write docs", description="Explain the API",
        created_by=creator.id, assignee_id=assignee.id if assignee else None,
        priority=MEDIUM, status=status, due_date=date(2030, 1, 1),
    )
    values.update(overrides)
    task = Task(**values)
    db.add(task)
    db.flush()
    return task


@pytest.fixture()
def world(db_session):
    """alice owns the project; bob and carol are members; dave is an outsider."""
    db = db_session
    alice, bob, carol, dave = (make_user(db, n) for n in ("Alice", "Bob", "Carol", "Dave"))
    project = Project(name="Apollo", description="demo", owner_id=alice.id)
    db.add(project)
    db.flush()
    for member in (alice, bob, carol):
        db.add(ProjectMember(project_id=project.id, user_id=member.id))
    db.flush()
    task = make_task(db, project, creator=bob, assignee=carol)  # Todo, fully filled
    db.commit()
    return dict(db=db, alice=alice, bob=bob, carol=carol, dave=dave, project=project, task=task)


# ------------------------------------------------------------------ project:view
def test_member_can_view_project(world):
    authorize(world["bob"], "project:view", world["project"])
    authorize(world["alice"], "project:view", world["project"])


def test_non_member_cannot_view_project_and_gets_404(world):
    with pytest.raises(NotFoundError):
        authorize(world["dave"], "project:view", world["project"])


# ------------------------------------------------ project:update / project:delete
@pytest.mark.parametrize("action", ["project:update", "project:delete"])
def test_owner_can_update_and_delete_project(world, action):
    authorize(world["alice"], action, world["project"])


@pytest.mark.parametrize("action", ["project:update", "project:delete"])
@pytest.mark.parametrize("who", ["bob", "dave"])
def test_non_owner_cannot_update_or_delete_project(world, action, who):
    with pytest.raises(ForbiddenError):
        authorize(world[who], action, world["project"])


def test_any_user_can_create_a_project(world):
    authorize(world["dave"], "project:create")


def test_only_owner_manages_members(world):
    authorize(world["alice"], "project:manage_members", world["project"])
    with pytest.raises(ForbiddenError):
        authorize(world["bob"], "project:manage_members", world["project"])


# ------------------------------------------------------------------- task:create
def test_member_can_create_task(world):
    authorize(world["bob"], "task:create", world["project"])


def test_non_member_cannot_create_task(world):
    with pytest.raises(ForbiddenError):
        authorize(world["dave"], "task:create", world["project"])


# ------------------------------------------------------------------- task:update
def test_creator_can_update_task(world):
    authorize(world["bob"], "task:update", world["task"])


def test_assignee_can_update_task(world):
    authorize(world["carol"], "task:update", world["task"])


def test_owner_who_is_neither_creator_nor_assignee_cannot_update(world):
    # Policy as written in the assignment: only creator or assignee.
    with pytest.raises(ForbiddenError):
        authorize(world["alice"], "task:update", world["task"])


def test_outsider_cannot_update_task(world):
    with pytest.raises(ForbiddenError):
        authorize(world["dave"], "task:update", world["task"])


def test_removed_member_cannot_update_their_old_task(world):
    db = world["db"]
    db.query(ProjectMember).filter_by(user_id=world["bob"].id).delete()
    db.commit()
    with pytest.raises(ForbiddenError):
        authorize(world["bob"], "task:update", world["task"])


# ------------------------------------------------------------------- task:delete
def test_owner_can_delete_todo_task(world):
    authorize(world["alice"], "task:delete", world["task"])


def test_owner_cannot_delete_task_that_is_not_todo(world):
    world["task"].status = IN_PROGRESS
    with pytest.raises(ForbiddenError):
        authorize(world["alice"], "task:delete", world["task"])


def test_creator_who_is_not_owner_cannot_delete_even_if_todo(world):
    with pytest.raises(ForbiddenError):
        authorize(world["bob"], "task:delete", world["task"])


# ----------------------------------------------------------------- task:complete
def test_complete_allowed_when_assignee_and_info_present(world):
    authorize_task_update(world["carol"], world["task"], {"status": COMPLETED})


def test_complete_denied_without_assignee(world):
    task = make_task(world["db"], world["project"], creator=world["bob"], assignee=None)
    with pytest.raises(ForbiddenError):
        authorize_task_update(world["bob"], task, {"status": COMPLETED})


def test_complete_allowed_when_the_same_update_adds_an_assignee(world):
    task = make_task(world["db"], world["project"], creator=world["bob"], assignee=None)
    authorize_task_update(
        world["bob"], task, {"status": COMPLETED, "assignee_id": world["carol"].id}
    )


@pytest.mark.parametrize("field, blank", [
    ("description", None), ("description", ""), ("description", "   "),
    ("title", ""), ("title", "   "),  # title is NOT NULL in the database
])
def test_complete_denied_when_required_text_is_missing_or_blank(world, field, blank):
    task = make_task(
        world["db"], world["project"], creator=world["bob"], assignee=world["carol"],
        **{field: blank},
    )
    with pytest.raises(ForbiddenError):
        authorize_task_update(world["bob"], task, {"status": COMPLETED})


def test_complete_denied_without_due_date(world):
    task = make_task(
        world["db"], world["project"], creator=world["bob"], assignee=world["carol"],
        due_date=None,
    )
    with pytest.raises(ForbiddenError):
        authorize_task_update(world["bob"], task, {"status": COMPLETED})


def test_complete_policy_is_skipped_for_non_completion_updates(world):
    task = make_task(world["db"], world["project"], creator=world["bob"], assignee=None,
                     description=None)
    authorize_task_update(world["bob"], task, {"status": IN_PROGRESS})  # no error


def test_cannot_blank_out_required_info_of_a_completed_task(world):
    task = make_task(world["db"], world["project"], creator=world["bob"],
                     assignee=world["carol"], status=COMPLETED)
    with pytest.raises(ForbiddenError):
        authorize_task_update(world["bob"], task, {"description": ""})


# ------------------------------------------------------------- engine behaviour
def test_unknown_action_is_denied_by_default(world):
    with pytest.raises(ForbiddenError):
        authorize(world["alice"], "project:teleport", world["project"])
    assert is_allowed(world["alice"], "project:teleport", world["project"]) is False


def test_default_policy_file_loads_and_covers_assignment_actions():
    actions = set(get_policy_engine().actions)
    assert {"project:view", "project:update", "project:delete", "task:create",
            "task:update", "task:delete", "task:complete"} <= actions


# ------------------------------------------------------ scopes mirror the policies
def test_list_scopes_agree_with_view_policies(world):
    db = world["db"]
    other_owner = world["dave"]
    hidden = Project(name="Secret", description="", owner_id=other_owner.id)
    db.add(hidden)
    db.flush()
    db.add(ProjectMember(project_id=hidden.id, user_id=other_owner.id))
    hidden_task = make_task(db, hidden, creator=other_owner)
    db.commit()

    all_projects = db.query(Project).all()
    all_tasks = db.query(Task).all()
    for user in (world["alice"], world["bob"], world["carol"], world["dave"]):
        by_scope = {p.id for p in db.scalars(visible_projects(user))}
        by_policy = {p.id for p in all_projects if is_allowed(user, "project:view", p)}
        assert by_scope == by_policy

        tasks_scope = {t.id for t in db.scalars(visible_tasks(user))}
        tasks_policy = {t.id for t in all_tasks if is_allowed(user, "task:view", t)}
        assert tasks_scope == tasks_policy

    assert hidden_task.id not in {t.id for t in db.scalars(visible_tasks(world["alice"]))}


# ----------------------------------------------------------- config validation
def engine_for(policy_body):
    return PolicyEngine.from_dict({"policies": {"x:y": policy_body}})


@pytest.mark.parametrize("body", [
    {"rule": {"attr": "user.id", "op": "nope", "ref": "resource.owner_id"}},   # bad operator
    {"rule": {"attr": "robot.id", "op": "is_not_null"}},                        # bad root
    {"rule": {"attr": "user.id", "op": "eq"}},                                  # missing operand
    {"rule": {"attr": "user.id", "op": "eq", "ref": "user.id", "value": 1}},    # both operands
    {"rule": {"attr": "user.id", "op": "is_null", "value": 1}},                 # unexpected operand
    {"rule": {"attr": "user.id", "op": "in", "value": "not-a-list"}},           # in needs list
    {"rule": {"all": []}},                                                      # empty list
    {"rule": {"all": [], "any": []}},                                           # two combinators
    {"rule": True, "deny_as": "banana"},                                        # bad deny_as
    {"rule": True, "surprise": 1},                                              # unknown key
    {"description": "no rule"},                                                 # missing rule
])
def test_invalid_policy_files_are_rejected_at_load_time(body):
    with pytest.raises(PolicyConfigError):
        engine_for(body)


def test_typo_in_attribute_fails_closed_instead_of_allowing(world):
    engine = engine_for({"rule": {"attr": "resource.no_such_field", "op": "is_null"}})
    with pytest.raises(PolicyEvaluationError):
        engine.evaluate(world["alice"], "x:y", world["project"])


def test_private_attributes_cannot_be_read_by_policies(world):
    engine = engine_for({"rule": {"attr": "resource.__class__", "op": "is_not_null"}})
    with pytest.raises(PolicyEvaluationError):
        engine.evaluate(world["alice"], "x:y", world["project"])


def test_custom_policies_support_in_not_any_and_all(world):
    engine = PolicyEngine.from_dict({"policies": {
        "demo:in": {"rule": {"attr": "resource.status", "op": "in", "value": ["Todo", "In Progress"]}},
        "demo:not": {"rule": {"not": {"attr": "resource.status", "op": "eq", "value": "Completed"}}},
    }})
    task = world["task"]
    assert engine.evaluate(world["alice"], "demo:in", task).allowed
    assert engine.evaluate(world["alice"], "demo:not", task).allowed
    task.status = COMPLETED
    assert not engine.evaluate(world["alice"], "demo:in", task).allowed
    assert not engine.evaluate(world["alice"], "demo:not", task).allowed


def test_null_comparisons_never_grant_access(world):
    task = make_task(world["db"], world["project"], creator=world["bob"], assignee=None)
    # carol is not the assignee; None must not equal anything, including None.
    assert is_allowed(world["dave"], "task:update", task) is False


def test_enum_equality_is_tolerant_of_naming_style():
    class Status(str, Enum):
        IN_PROGRESS = "In Progress"

    assert values_equal(Status.IN_PROGRESS, "In Progress")
    assert values_equal(Status.IN_PROGRESS, "in_progress")
    assert not values_equal(Status.IN_PROGRESS, "Todo")
