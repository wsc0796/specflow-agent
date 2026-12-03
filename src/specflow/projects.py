"""T-002 Project repository, service, and HTTP boundary."""

from collections.abc import Generator
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from specflow.business_sql import find_full_value, insert_full_value, is_mysql
from specflow.db import Project

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    repository_path: str = Field(min_length=1, max_length=1024, pattern=r"\S")


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    repository_alias: str
    latest_scan_id: str | None
    context_version: int
    status: str
    created_at: datetime
    updated_at: datetime


class ProjectRepository:
    def get(self, session: Session, project_id: str) -> Project | None:
        return session.get(Project, project_id)

    def get_by_path(self, session: Session, path: str) -> Project | None:
        if is_mysql(session.get_bind()):
            row = find_full_value(session.connection(), "projects", path)
            return session.get(Project, row["id"]) if row else None
        return session.scalar(select(Project).where(Project.repository_path == path))

    def add(self, session: Session, project: Project) -> Project:
        session.add(project)
        session.flush()
        return project


class ProjectService:
    def __init__(self, repository: ProjectRepository) -> None:
        self.repository = repository

    def create(self, session: Session, payload: ProjectCreate) -> Project:
        database = session.info.get("specflow_database")
        if is_mysql(session.get_bind()):
            if database is None:
                raise RuntimeError("Project writes require the bound database write session")
            from uuid import uuid4

            # The original dependency is a read session. No read-to-write upgrade:
            # the explicit writer is bound to the instance's physical connection.
            with database.write_session() as writer:
                try:
                    identifier = str(uuid4())
                    insert_full_value(
                        writer.connection(),
                        "projects",
                        {
                            "id": identifier,
                            **payload.model_dump(),
                            "context_version": 0,
                            "status": "registered",
                        },
                    )
                    project = writer.get(Project, identifier)
                    writer.expunge(project)
                except IntegrityError as error:
                    raise ValueError("duplicate path") from error
            return project
        if self.repository.get_by_path(session, payload.repository_path):
            raise ValueError("duplicate path")
        try:
            project = self.repository.add(session, Project(**payload.model_dump()))
            session.commit()
            return project
        except IntegrityError as error:
            session.rollback()
            raise ValueError("duplicate path") from error

    def get(self, session: Session, project_id: str) -> Project:
        project = self.repository.get(session, project_id)
        if project is None:
            raise LookupError("project not found")
        return project


def _project_read(project: Project) -> ProjectRead:
    """Build a public Project response without exposing its local path."""
    return ProjectRead(
        id=project.id,
        name=project.name,
        repository_alias=project.name,
        latest_scan_id=project.latest_scan_id,
        context_version=project.context_version,
        status=project.status,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def get_session(request: Request) -> Generator[Session, None, None]:
    yield from request.app.state.database.sessions()


SessionDependency = Annotated[Session, Depends(get_session)]


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    request: Request,
    session: SessionDependency,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None,
) -> ProjectRead:
    try:
        request.app.state.security.validate_repository_path(payload.repository_path)
        if idempotency_key is not None:
            return _idempotent_project(payload, request, idempotency_key)
        return _project_read(ProjectService(ProjectRepository()).create(session, payload))
    except ValueError as error:
        raise HTTPException(409, "A project with this repository_path already exists.") from error


def _idempotent_project(payload, request, key):
    from uuid import uuid4

    from specflow.contract_review.common import ReviewError, digest

    base = getattr(request.app.state, "contract_reviews", None)
    if base is None:
        raise ReviewError("DEPENDENCY_UNAVAILABLE", "幂等项目创建需要已配置运行服务。", 503)
    scope, key_hash, payload_hash = (
        "ui:project:create",
        base.key_hash(key),
        digest(payload.model_dump()),
    )
    try:
        with base.store.transaction() as conn:
            prior = base.replay(conn, scope, key_hash, payload_hash)
            if prior:
                return ProjectRead.model_validate(prior[1])
            project_id = str(uuid4())
            if is_mysql(conn):
                insert_full_value(
                    conn,
                    "projects",
                    {
                        "id": project_id,
                        **payload.model_dump(),
                        "context_version": 0,
                        "status": "registered",
                    },
                )
            else:
                conn.execute(insert(Project).values(id=project_id, **payload.model_dump()))
            row = (
                conn.execute(select(Project.__table__).where(Project.id == project_id))
                .mappings()
                .one()
            )
            result = {name: value for name, value in row.items() if name != "repository_path"}
            result["repository_alias"] = result["name"]
            public = ProjectRead.model_validate(result)
            base.remember(conn, scope, key_hash, payload_hash, 201, public.model_dump(mode="json"))
            return public
    except IntegrityError as error:
        raise ValueError("duplicate path") from error


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(project_id: str, session: SessionDependency) -> ProjectRead:
    try:
        return _project_read(ProjectService(ProjectRepository()).get(session, project_id))
    except LookupError as error:
        raise HTTPException(404, "Project not found.") from error
