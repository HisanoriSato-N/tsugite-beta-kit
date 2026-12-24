"""Basic project CRUD.

ログイン必須化：一覧は自分の会社のプロジェクトだけ（会社の印は ownership.py）。
作るのは管理者・作る人だけ（main.py の require_manager）。
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ownership
from ..auth import require_user
from ..db import AppUser, Project, get_db
from ..schemas import ProjectCreate, ProjectOut

router = APIRouter(prefix="/projects", tags=["projects"])


def _out(p: Project) -> ProjectOut:
    out = ProjectOut.model_validate(p)
    out.name = ownership.display_name(p)
    return out


@router.get("", response_model=List[ProjectOut])
def list_projects(
    db: Session = Depends(get_db), user: AppUser = Depends(require_user)
) -> List[ProjectOut]:
    rows = db.execute(select(Project).order_by(Project.created_at.desc())).scalars().all()
    return [_out(p) for p in rows if ownership.same_tenant(ownership.tenant_of_project(p), user)]


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(
    body: ProjectCreate, db: Session = Depends(get_db), user: AppUser = Depends(require_user)
) -> ProjectOut:
    project = Project(name=ownership.project_name_for(user.tenant_id, body.name))
    db.add(project)
    db.commit()
    db.refresh(project)
    return _out(project)
