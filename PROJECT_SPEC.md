# PROJECT_SPEC: Project Management Platform (Trello/Jira-like)

This file is the single source of truth. Any AI tool or developer must read it
before writing code. Do not deviate from it without updating it first.

## Stack
- Backend: Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2,
  PostgreSQL 16, Argon2 (argon2-cffi), PyJWT, Pytest, httpx
- Frontend: React + Vite + TypeScript, Tailwind CSS, React Router,
  TanStack Query, React Hook Form + Zod, Axios
- DevOps: Docker, Docker Compose, GitHub Actions

## Backend structure
backend/app/
  main.py
  core/           config.py, security.py, exceptions.py, logging.py
  database/       connection.py, base.py
  models/         user.py, project.py, project_member.py, task.py
  schemas/        Pydantic request/response models
  routers/        thin HTTP layer only
  services/       business logic
  authorization/  policy_engine.py, project_policies.py, task_policies.py
  tests/
backend/alembic/  migrations

## Hard rules
1. Routers are thin: parse request, load resource, call authorize(), call service.
2. NO permission checks in routers or services. All access decisions go through
   authorize(user, action, resource) in app/authorization.
3. RBAC / roles are forbidden. Use Policy-Based Access Control only.
4. List, search and dashboard queries use a policy query scope: only projects
   where the user is a member. Never return other users' data.
5. Consistent response envelope: {success, message, data} and
   {success:false, error:{code, message, details}}.
6. Centralized exception handlers. Never expose stack traces or DB errors.
7. Secrets only via environment variables. Provide .env.example. Never commit .env.
8. Database changes only via Alembic migrations (no create_all at startup).

## Data model
- users: id (UUID), name, email (unique), password_hash, created_at, updated_at
- projects: id, name, description, owner_id -> users, created_at, updated_at
- project_members: id, project_id, user_id, joined_at,
  UNIQUE(project_id, user_id). The owner also gets a member row on creation.
- tasks: id, project_id, title, description, created_by -> users,
  assignee_id -> users (nullable), priority (Low/Medium/High),
  status (Todo/In Progress/Completed), due_date, created_at, updated_at
- refresh_tokens (bonus): id, user_id, token_hash, expires_at, revoked_at
- audit_logs (bonus): id, user_id, action, resource_type, resource_id,
  allowed, created_at
- Indexes: project_members(user_id), project_members(project_id),
  tasks(project_id, status), tasks(assignee_id), tasks(priority)
- Deleting a project cascades to members and tasks.

## Policies (action -> rule)
- project:view    -> user is a member of the project
- project:update  -> user is the project owner
- project:delete  -> user is the project owner
- task:create     -> user is a member of the project
- task:update     -> user created the task OR task is assigned to the user
- task:delete     -> task.status == Todo AND user is the project owner
- task:complete   -> task has an assignee AND title, description, priority
                     and due_date are all present
Completing a task requires BOTH task:update and task:complete.

## Definitions and assumptions
- Active project = has at least one task whose status != Completed.
- Pending task = status != Completed.
- Assignee must be a member of the task's project.
- Removing a member sets their assigned tasks' assignee_id to NULL.
- The project owner cannot be removed from the project.
- Non-member reading a project gets 404; forbidden actions on visible
  resources get 403.
- Logout revokes the refresh token server-side; the client drops the access token.

## API
Auth:      POST /api/auth/register, /login, /refresh, /logout; GET /api/auth/me
Projects:  POST/GET /api/projects; GET/PUT/DELETE /api/projects/{id}
Members:   POST/GET /api/projects/{id}/members; DELETE /api/projects/{id}/members/{user_id}
Tasks:     POST/GET /api/projects/{id}/tasks; GET/PUT/PATCH/DELETE /api/tasks/{id}
Search:    GET /api/tasks?search=&status=&priority=&project_id=&page=&limit=
Dashboard: GET /api/dashboard/stats
Pagination response: {items, page, limit, total, total_pages}

## Frontend pages
Login, Register, Dashboard (5 stat cards), Projects, Project Details
(members + tasks), Task Details. Loading, empty and error states, form validation.
Status changes via dropdown. Owner-only buttons hidden in UI, but the backend
is the source of truth.

## Commit style
One commit per phase with a clear message, e.g. "Implement PBAC authorization".
