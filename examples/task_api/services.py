"""Transactional project and task operations shared by HTTP handlers."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from psycopg.errors import UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from examples.task_api.models import Membership, Project, Task, User
from examples.task_api.schemas import Status

_NEXT: dict[str, Status] = {"todo": "in_progress", "in_progress": "done"}


def commit_project_change(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if (
            isinstance(error.orig, UniqueViolation)
            and error.orig.diag.constraint_name == "projects_owner_name_key"
        ):
            raise HTTPException(409) from None
        raise


def create_owned_project(db: Session, owner_id: UUID, name: str) -> Project:
    project = Project(owner_id=owner_id, name=name)
    db.add(project)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        if (
            isinstance(error.orig, UniqueViolation)
            and error.orig.diag.constraint_name == "projects_owner_name_key"
        ):
            raise HTTPException(409) from None
        raise
    db.add(Membership(project_id=project.id, user_id=owner_id, role="owner"))
    commit_project_change(db)
    return project


Access = Literal["read", "tasks", "owner"]


def project_access(
    db: Session,
    project_id: UUID,
    user_id: UUID,
    access: Access = "read",
) -> Project:
    lookup = (
        select(Project, Membership.role)
        .join(Membership, Membership.project_id == Project.id)
        .where(Project.id == project_id, Membership.user_id == user_id)
    )

    def authorize() -> Project:
        result = db.execute(lookup).one_or_none()
        if result is None:
            raise HTTPException(404)
        project, role = result
        if access != "read" and role != "owner" and (access != "tasks" or role != "editor"):
            raise HTTPException(403)
        return project

    project = authorize()
    if access != "read":
        # No-key update excludes competing project mutations while remaining
        # compatible with foreign key checks on tasks and memberships.
        lock = select(Project.id).where(Project.id == project_id).with_for_update(key_share=True)
        if db.scalar(lock) is None:
            raise HTTPException(404)
        project = authorize()
    return project


def task_access(db: Session, task_id: UUID, user_id: UUID, *, write: bool = False) -> Task:
    query = select(Task).where(Task.id == task_id)
    if write:
        project_id = db.scalar(select(Task.project_id).where(Task.id == task_id))
        if project_id is None:
            raise HTTPException(404)
        project_access(db, project_id, user_id, "tasks")
        query = query.with_for_update(of=Task)
    else:
        query = query.join(Membership, Membership.project_id == Task.project_id).where(
            Membership.user_id == user_id
        )
    task = db.scalar(query)
    if task is None:
        raise HTTPException(404)
    return task


def put_membership(
    db: Session,
    project: Project,
    user_id: UUID,
    role: Literal["editor", "viewer"],
) -> Membership:
    if user_id == project.owner_id:
        raise HTTPException(409)
    if db.get(User, user_id) is None:
        raise HTTPException(404)
    member = db.get(Membership, (project.id, user_id))
    if member is None:
        member = Membership(project_id=project.id, user_id=user_id, role=role)
        db.add(member)
    else:
        member.role = role
    db.commit()
    return member


def remove_membership(db: Session, project: Project, user_id: UUID) -> None:
    if user_id == project.owner_id:
        raise HTTPException(409)
    member = db.get(Membership, (project.id, user_id))
    if member is None:
        raise HTTPException(404)
    db.delete(member)
    db.commit()


def update_task_status(task: Task, next_status: Status) -> None:
    if next_status != task.status and _NEXT.get(task.status) != next_status:
        raise HTTPException(409)
    task.status = next_status
