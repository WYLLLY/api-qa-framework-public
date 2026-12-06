"""HTTP translation for authenticated project workflows."""

from collections.abc import Callable, Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from examples.task_api.auth import TTL_SECONDS, issue_token, password_matches, token_identity
from examples.task_api.errors import unauthorized
from examples.task_api.models import Membership, Project, Task, User
from examples.task_api.schemas import (
    Login,
    MembershipInput,
    MembershipRead,
    ProjectCreate,
    ProjectPage,
    ProjectPatch,
    ProjectRead,
    Status,
    TaskCreate,
    TaskPage,
    TaskPatch,
    TaskRead,
    Token,
    UserRead,
)
from examples.task_api.services import (
    commit_project_change,
    create_owned_project,
    project_access,
    put_membership,
    remove_membership,
    task_access,
    update_task_status,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10000)]


def project_routes(
    session: Callable[[], Iterator[Session]], jwt_key: str, dummy_hash: str
) -> APIRouter:
    router = APIRouter(prefix="/v1")
    DB = Annotated[Session, Depends(session)]
    bearer = HTTPBearer(auto_error=False)

    def authenticated(
        db: DB, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
    ) -> User:
        if credentials is None:
            raise unauthorized()
        identity = token_identity(credentials.credentials, jwt_key)
        user = db.get(User, identity) if identity is not None else None
        if user is None:
            raise unauthorized()
        return user

    Actor = Annotated[User, Depends(authenticated)]

    @router.post("/auth/login")
    def login(payload: Login, db: DB) -> Token:
        user = db.scalar(select(User).where(User.username == payload.username))
        encoded = user.password_hash if user is not None else dummy_hash
        if not password_matches(encoded, payload.password) or user is None:
            raise unauthorized()
        return Token(
            access_token=issue_token(user.id, jwt_key), token_type="Bearer", expires_in=TTL_SECONDS
        )

    @router.get("/me")
    def me(actor: Actor) -> UserRead:
        return UserRead.model_validate(actor)

    @router.post("/projects", status_code=201)
    def create_project(payload: ProjectCreate, db: DB, actor: Actor) -> ProjectRead:
        return ProjectRead.model_validate(create_owned_project(db, actor.id, payload.name))

    @router.get("/projects")
    def list_projects(db: DB, actor: Actor, limit: Limit = 20, offset: Offset = 0) -> ProjectPage:
        visible = Project.id.in_(
            select(Membership.project_id).where(Membership.user_id == actor.id)
        )
        rows = db.scalars(
            select(Project)
            .where(visible)
            .order_by(Project.created_at, Project.id)
            .limit(limit)
            .offset(offset)
        ).all()
        total = db.scalar(select(func.count()).select_from(Project).where(visible))
        return ProjectPage(
            items=[ProjectRead.model_validate(row) for row in rows],
            total=total or 0,
            limit=limit,
            offset=offset,
        )

    @router.get("/projects/{project_id}")
    def get_project(project_id: UUID, db: DB, actor: Actor) -> ProjectRead:
        return ProjectRead.model_validate(project_access(db, project_id, actor.id))

    @router.patch("/projects/{project_id}")
    def update_project(
        project_id: UUID, payload: ProjectPatch, db: DB, actor: Actor
    ) -> ProjectRead:
        project = project_access(db, project_id, actor.id, "owner")
        if payload.name is None:
            raise HTTPException(422)
        project.name = payload.name
        commit_project_change(db)
        return ProjectRead.model_validate(project)

    @router.delete("/projects/{project_id}", status_code=204)
    def delete_project(project_id: UUID, db: DB, actor: Actor) -> Response:
        db.delete(project_access(db, project_id, actor.id, "owner"))
        db.commit()
        return Response(status_code=204)

    @router.put("/projects/{project_id}/members/{user_id}")
    def put_member(
        project_id: UUID, user_id: UUID, payload: MembershipInput, db: DB, actor: Actor
    ) -> MembershipRead:
        project = project_access(db, project_id, actor.id, "owner")
        return MembershipRead.model_validate(put_membership(db, project, user_id, payload.role))

    @router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
    def delete_member(project_id: UUID, user_id: UUID, db: DB, actor: Actor) -> Response:
        project = project_access(db, project_id, actor.id, "owner")
        remove_membership(db, project, user_id)
        return Response(status_code=204)

    @router.post("/projects/{project_id}/tasks", status_code=201)
    def create_task(project_id: UUID, payload: TaskCreate, db: DB, actor: Actor) -> TaskRead:
        project_access(db, project_id, actor.id, "tasks")
        task = Task(
            project_id=project_id,
            title=payload.title,
            description=payload.description,
            priority=payload.priority,
            status="todo",
        )
        db.add(task)
        db.commit()
        return TaskRead.model_validate(task)

    @router.get("/projects/{project_id}/tasks")
    def list_tasks(
        project_id: UUID,
        db: DB,
        actor: Actor,
        limit: Limit = 20,
        offset: Offset = 0,
        status: Status | None = None,
    ) -> TaskPage:
        project_access(db, project_id, actor.id)
        filters = [Task.project_id == project_id]
        if status is not None:
            filters.append(Task.status == status)
        rows = db.scalars(
            select(Task)
            .where(*filters)
            .order_by(Task.created_at, Task.id)
            .limit(limit)
            .offset(offset)
        ).all()
        total = db.scalar(select(func.count()).select_from(Task).where(*filters))
        return TaskPage(
            items=[TaskRead.model_validate(row) for row in rows],
            total=total or 0,
            limit=limit,
            offset=offset,
        )

    @router.get("/tasks/{task_id}")
    def get_task(task_id: UUID, db: DB, actor: Actor) -> TaskRead:
        return TaskRead.model_validate(task_access(db, task_id, actor.id))

    @router.patch("/tasks/{task_id}")
    def update_task(task_id: UUID, payload: TaskPatch, db: DB, actor: Actor) -> TaskRead:
        task = task_access(db, task_id, actor.id, write=True)
        if payload.status is not None:
            update_task_status(task, payload.status)
        if payload.title is not None:
            task.title = payload.title
        if payload.priority is not None:
            task.priority = payload.priority
        if "description" in payload.model_fields_set:
            task.description = payload.description
        db.commit()
        return TaskRead.model_validate(task)

    @router.delete("/tasks/{task_id}", status_code=204)
    def delete_task(task_id: UUID, db: DB, actor: Actor) -> Response:
        db.delete(task_access(db, task_id, actor.id, write=True))
        db.commit()
        return Response(status_code=204)

    return router
