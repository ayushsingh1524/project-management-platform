"""End-to-end API tests: projects, members, tasks, search/filter/pagination, dashboard."""
from datetime import date, timedelta

import pytest

PASSWORD = "Passw0rd123"


class Actor:
    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.email = f"{name.lower()}@example.com"
        reg = client.post("/api/auth/register", json={"name": name, "email": self.email, "password": PASSWORD})
        assert reg.status_code == 201, reg.text
        self.id = reg.json()["data"]["id"]
        login = client.post("/api/auth/login", json={"email": self.email, "password": PASSWORD})
        self.headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    def request(self, method, url, **kwargs):
        return self.client.request(method, url, headers=self.headers, **kwargs)

    def get(self, url, **kw): return self.request("GET", url, **kw)
    def post(self, url, **kw): return self.request("POST", url, **kw)
    def patch(self, url, **kw): return self.request("PATCH", url, **kw)
    def put(self, url, **kw): return self.request("PUT", url, **kw)
    def delete(self, url, **kw): return self.request("DELETE", url, **kw)


@pytest.fixture()
def people(client):
    return {n: Actor(client, n) for n in ("Alice", "Bob", "Carol", "Dave")}


def create_project(actor, name="Apollo", description="Moon landing"):
    response = actor.post("/api/projects", json={"name": name, "description": description})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def add_member(owner, project_id, who):
    response = owner.post(f"/api/projects/{project_id}/members", json={"email": who.email})
    assert response.status_code == 201, response.text


def create_task(actor, project_id, **fields):
    payload = {"title": "Write docs", "description": "Explain the API", "due_date": "2030-01-01"}
    payload.update(fields)
    response = actor.post(f"/api/projects/{project_id}/tasks", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["data"]


@pytest.fixture()
def team(people):
    """Alice owns 'Apollo'; Bob and Carol are members; Dave is an outsider."""
    project = create_project(people["Alice"])
    add_member(people["Alice"], project["id"], people["Bob"])
    add_member(people["Alice"], project["id"], people["Carol"])
    return {**people, "project": project, "pid": project["id"]}


# ===================================================================== projects
def test_create_project_makes_owner_a_member(people):
    project = create_project(people["Alice"])
    assert project["owner_id"] == people["Alice"].id
    assert project["member_count"] == 1
    assert project["members"][0]["is_owner"] is True


def test_project_endpoints_require_authentication(client):
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/projects", json={"name": "x"}).status_code == 401


def test_project_validation(people):
    alice = people["Alice"]
    assert alice.post("/api/projects", json={"name": "   "}).status_code == 422
    assert alice.post("/api/projects", json={}).status_code == 422
    assert alice.post("/api/projects", json={"name": "ok", "owner_id": "x"}).status_code == 422


def test_list_shows_only_projects_user_belongs_to(team, people):
    create_project(people["Dave"], name="Secret")
    mine = team["Bob"].get("/api/projects").json()["data"]
    assert [p["name"] for p in mine["items"]] == ["Apollo"]
    assert mine["total"] == 1
    dave_names = [p["name"] for p in team["Dave"].get("/api/projects").json()["data"]["items"]]
    assert dave_names == ["Secret"]


def test_project_list_search_and_pagination(people):
    alice = people["Alice"]
    for name in ("Alpha", "Beta", "Gamma"):
        create_project(alice, name=name, description="")
    page = alice.get("/api/projects", params={"limit": 2, "page": 1}).json()["data"]
    assert (page["total"], page["total_pages"], len(page["items"])) == (3, 2, 2)
    page2 = alice.get("/api/projects", params={"limit": 2, "page": 2}).json()["data"]
    assert len(page2["items"]) == 1
    found = alice.get("/api/projects", params={"search": "bet"}).json()["data"]
    assert [p["name"] for p in found["items"]] == ["Beta"]
    assert alice.get("/api/projects", params={"limit": 1000}).status_code == 422


def test_get_project_member_vs_outsider(team):
    ok = team["Bob"].get(f"/api/projects/{team['pid']}")
    assert ok.status_code == 200
    assert {m["email"] for m in ok.json()["data"]["members"]} == {
        "alice@example.com", "bob@example.com", "carol@example.com"}
    assert team["Dave"].get(f"/api/projects/{team['pid']}").status_code == 404


def test_missing_project_and_hidden_project_look_identical(team):
    hidden = team["Dave"].get(f"/api/projects/{team['pid']}")
    missing = team["Dave"].get("/api/projects/00000000-0000-0000-0000-000000000000")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["error"]["message"] == missing.json()["error"]["message"]


def test_update_project_owner_member_outsider(team):
    url = f"/api/projects/{team['pid']}"
    assert team["Alice"].patch(url, json={"name": "Apollo 2"}).json()["data"]["name"] == "Apollo 2"
    assert team["Alice"].put(url, json={"description": "new"}).status_code == 200
    assert team["Bob"].patch(url, json={"name": "Hack"}).status_code == 403
    assert team["Dave"].patch(url, json={"name": "Hack"}).status_code == 404
    assert team["Alice"].patch(url, json={}).status_code == 422
    assert team["Alice"].patch(url, json={"name": None}).status_code == 422


def test_delete_project_owner_only_and_removes_tasks(team):
    create_task(team["Bob"], team["pid"])
    url = f"/api/projects/{team['pid']}"
    assert team["Bob"].delete(url).status_code == 403
    assert team["Dave"].delete(url).status_code == 404
    assert team["Alice"].delete(url).status_code == 204
    assert team["Alice"].get(url).status_code == 404
    assert team["Alice"].get("/api/tasks").json()["data"]["total"] == 0


# ====================================================================== members
def test_owner_adds_member_who_then_gains_access(people):
    project = create_project(people["Alice"])
    pid = project["id"]
    assert people["Bob"].get(f"/api/projects/{pid}").status_code == 404
    add_member(people["Alice"], pid, people["Bob"])
    assert people["Bob"].get(f"/api/projects/{pid}").status_code == 200


def test_add_member_errors(team):
    url = f"/api/projects/{team['pid']}/members"
    dup = team["Alice"].post(url, json={"email": "bob@example.com"})
    assert (dup.status_code, dup.json()["error"]["code"]) == (409, "already_member")
    unknown = team["Alice"].post(url, json={"email": "ghost@example.com"})
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "user_not_found")
    assert team["Bob"].post(url, json={"email": "dave@example.com"}).status_code == 403
    assert team["Dave"].post(url, json={"email": "dave@example.com"}).status_code == 404
    assert team["Alice"].post(url, json={"email": "nope"}).status_code == 422


def test_remove_member_unassigns_their_tasks(team):
    task = create_task(team["Alice"], team["pid"], assignee_id=team["Bob"].id)
    url = f"/api/projects/{team['pid']}/members/{team['Bob'].id}"
    assert team["Carol"].delete(url).status_code == 403
    assert team["Alice"].delete(url).status_code == 204
    assert team["Bob"].get(f"/api/projects/{team['pid']}").status_code == 404
    assert team["Alice"].get(f"/api/tasks/{task['id']}").json()["data"]["assignee"] is None
    again = team["Alice"].delete(url)
    assert (again.status_code, again.json()["error"]["code"]) == (404, "member_not_found")


def test_cannot_remove_the_owner(team):
    response = team["Alice"].delete(f"/api/projects/{team['pid']}/members/{team['Alice'].id}")
    assert (response.status_code, response.json()["error"]["code"]) == (400, "cannot_remove_owner")


# ======================================================================== tasks
def test_member_creates_task_defaults(team):
    task = create_task(team["Bob"], team["pid"])
    assert task["status"] == "Todo"
    assert task["priority"] == "Medium"
    assert task["created_by"]["id"] == team["Bob"].id
    assert task["assignee"] is None


def test_task_creation_permissions_and_validation(team):
    url = f"/api/projects/{team['pid']}/tasks"
    assert team["Dave"].post(url, json={"title": "x"}).status_code == 404
    assert team["Bob"].post(url, json={"title": "  "}).status_code == 422
    assert team["Bob"].post(url, json={"title": "x", "status": "Completed"}).status_code == 422
    assert team["Bob"].post(url, json={"title": "x", "priority": "Urgent"}).status_code == 422
    bad = team["Bob"].post(url, json={"title": "x", "assignee_id": team["Dave"].id})
    assert (bad.status_code, bad.json()["error"]["code"]) == (400, "invalid_assignee")
    ok = team["Bob"].post(url, json={"title": "x", "assignee_id": team["Carol"].id})
    assert ok.status_code == 201 and ok.json()["data"]["assignee"]["email"] == "carol@example.com"


def test_get_task_member_vs_outsider(team):
    task = create_task(team["Bob"], team["pid"])
    assert team["Carol"].get(f"/api/tasks/{task['id']}").status_code == 200
    assert team["Dave"].get(f"/api/tasks/{task['id']}").status_code == 404


def test_update_task_creator_assignee_owner_outsider(team):
    task = create_task(team["Bob"], team["pid"], assignee_id=team["Carol"].id)
    url = f"/api/tasks/{task['id']}"
    assert team["Bob"].patch(url, json={"title": "By creator"}).status_code == 200
    assert team["Carol"].patch(url, json={"status": "In Progress"}).json()["data"]["status"] == "In Progress"
    assert team["Alice"].patch(url, json={"title": "By owner"}).status_code == 403  # PBAC rule as specified
    assert team["Dave"].patch(url, json={"title": "Hack"}).status_code == 404
    assert team["Bob"].patch(url, json={"assignee_id": team["Dave"].id}).status_code == 400
    assert team["Bob"].patch(url, json={}).status_code == 422
    assert team["Bob"].patch(url, json={"status": None}).status_code == 422


def test_task_completion_rules(team):
    pid = team["pid"]
    unassigned = create_task(team["Bob"], pid)
    denied = team["Bob"].patch(f"/api/tasks/{unassigned['id']}", json={"status": "Completed"})
    assert denied.status_code == 403
    # assigning and completing in one request satisfies the policy
    done = team["Bob"].patch(
        f"/api/tasks/{unassigned['id']}", json={"status": "Completed", "assignee_id": team["Carol"].id})
    assert done.status_code == 200 and done.json()["data"]["status"] == "Completed"

    no_description = create_task(team["Bob"], pid, description=None, assignee_id=team["Carol"].id)
    assert team["Carol"].patch(
        f"/api/tasks/{no_description['id']}", json={"status": "Completed"}).status_code == 403
    fixed = team["Carol"].patch(
        f"/api/tasks/{no_description['id']}", json={"status": "Completed", "description": "Now documented"})
    assert fixed.status_code == 200


def test_task_delete_rules(team):
    pid = team["pid"]
    task = create_task(team["Bob"], pid, assignee_id=team["Carol"].id)
    url = f"/api/tasks/{task['id']}"
    assert team["Bob"].delete(url).status_code == 403      # creator, but not the owner
    assert team["Dave"].delete(url).status_code == 404
    team["Carol"].patch(url, json={"status": "In Progress"})
    assert team["Alice"].delete(url).status_code == 403    # owner, but not Todo
    team["Carol"].patch(url, json={"status": "Todo"})
    assert team["Alice"].delete(url).status_code == 204
    assert team["Alice"].get(url).status_code == 404


# ============================================ listing: search / filter / paginate
@pytest.fixture()
def populated(team):
    pid, bob, carol = team["pid"], team["Bob"], team["Carol"]
    create_task(bob, pid, title="Fix login bug", priority="High", assignee_id=carol.id)
    create_task(bob, pid, title="Write README", description="docs for 100% coverage", priority="Low")
    create_task(bob, pid, title="Design logo", priority="Medium", assignee_id=bob.id)
    t4 = create_task(bob, pid, title="Deploy app", priority="High", assignee_id=carol.id)
    bob.patch(f"/api/tasks/{t4['id']}", json={"status": "In Progress"})
    carol.patch(f"/api/tasks/{t4['id']}", json={"status": "In Progress"})
    return team


def titles(response):
    return sorted(t["title"] for t in response.json()["data"]["items"])


def test_task_search_filters_and_combinations(populated):
    bob, url = populated["Bob"], f"/api/projects/{populated['pid']}/tasks"
    assert titles(bob.get(url, params={"search": "LOGIN"})) == ["Fix login bug"]
    assert titles(bob.get(url, params={"search": "docs"})) == ["Write README"]    # description match
    assert titles(bob.get(url, params={"status": "In Progress"})) == ["Deploy app"]
    assert titles(bob.get(url, params={"priority": "High"})) == ["Deploy app", "Fix login bug"]
    assert titles(bob.get(url, params={"priority": "High", "status": "Todo"})) == ["Fix login bug"]
    assert titles(populated["Carol"].get(url, params={"assigned_to_me": True})) == ["Deploy app", "Fix login bug"]
    assert titles(bob.get(url, params={"assignee_id": populated["Bob"].id})) == ["Design logo"]
    assert bob.get(url, params={"status": "Nonsense"}).status_code == 422


def test_search_treats_percent_and_underscore_literally(populated):
    bob = populated["Bob"]
    assert titles(bob.get("/api/tasks", params={"search": "100%"})) == ["Write README"]
    assert titles(bob.get("/api/tasks", params={"search": "%"})) == ["Write README"]
    assert titles(bob.get("/api/tasks", params={"search": "_"})) == []


def test_task_pagination_and_sorting(populated):
    bob = populated["Bob"]
    first = bob.get("/api/tasks", params={"limit": 3, "page": 1, "sort_by": "title", "order": "asc"}).json()["data"]
    assert (first["total"], first["total_pages"], first["page"], first["limit"]) == (4, 2, 1, 3)
    assert [t["title"] for t in first["items"]] == ["Deploy app", "Design logo", "Fix login bug"]
    second = bob.get("/api/tasks", params={"limit": 3, "page": 2, "sort_by": "title", "order": "asc"}).json()["data"]
    assert [t["title"] for t in second["items"]] == ["Write README"]
    assert bob.get("/api/tasks", params={"page": 0}).status_code == 422
    assert bob.get("/api/tasks", params={"sort_by": "password"}).status_code == 422


def test_global_task_list_never_leaks_other_projects(populated, people):
    secret = create_project(people["Dave"], name="Secret")
    create_task(people["Dave"], secret["id"], title="Top secret plan")
    bob_titles = titles(populated["Bob"].get("/api/tasks", params={"limit": 100}))
    assert "Top secret plan" not in bob_titles
    assert titles(populated["Bob"].get("/api/tasks", params={"search": "secret"})) == []
    leak_try = populated["Bob"].get("/api/tasks", params={"project_id": secret["id"]})
    assert leak_try.json()["data"]["total"] == 0
    assert populated["Bob"].get(f"/api/projects/{secret['id']}/tasks").status_code == 404


# ===================================================================== dashboard
def test_dashboard_stats(populated, people):
    pid = populated["pid"]
    bob, carol, alice = populated["Bob"], populated["Carol"], populated["Alice"]
    overdue = create_task(bob, pid, title="Late", due_date=(date.today() - timedelta(days=3)).isoformat(),
                          assignee_id=carol.id)
    done = create_task(bob, pid, title="Finished", assignee_id=carol.id)
    assert carol.patch(f"/api/tasks/{done['id']}", json={"status": "Completed"}).status_code == 200
    second = create_project(alice, name="Empty project")        # no tasks -> not active
    create_project(people["Dave"], name="Not mine")

    stats = carol.get("/api/dashboard/stats").json()["data"]
    assert stats["total_projects"] == 1
    assert stats["active_projects"] == 1
    assert stats["total_tasks"] == 6
    assert stats["completed_tasks"] == 1
    assert stats["pending_tasks"] == 5
    assert stats["overdue_tasks"] == 1
    assert stats["assigned_to_me"] == 3          # login bug, deploy, late (Finished is completed)

    stats_alice = alice.get("/api/dashboard/stats").json()["data"]
    assert (stats_alice["total_projects"], stats_alice["active_projects"]) == (2, 1)
    assert stats_alice["total_tasks"] == 6
    assert people["Dave"].get("/api/dashboard/stats").json()["data"]["total_tasks"] == 0
    assert second["task_count"] == 0 and overdue["status"] == "Todo"


def test_dashboard_requires_auth(client):
    assert client.get("/api/dashboard/stats").status_code == 401


# ================================================================ documentation
def test_openapi_schema_builds_and_documents_all_endpoints(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    for path in ("/api/projects", "/api/projects/{project_id}", "/api/projects/{project_id}/members",
                 "/api/projects/{project_id}/tasks", "/api/tasks", "/api/tasks/{task_id}",
                 "/api/dashboard/stats", "/api/auth/login"):
        assert path in paths
