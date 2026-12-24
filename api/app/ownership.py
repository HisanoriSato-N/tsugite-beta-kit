"""アップロード・ジョブがどの会社のものか（ログイン必須化）。

表は変えない：
- アップロード（videos）には会社の列が無い。アップロードのたびに作るプロジェクト（projects.name）に
  会社の印「tenant:<会社の id>|」を付け、そこから動画の会社を判定する。
- ジョブは今までどおり meta_json の tenant_id に会社を持つ。
会社の印の無いもの（ログイン必須にする前に作られたもの）は、どの会社のものでもない（誰も触れない）。
将来、videos・projects に tenant_id の列を足せば、この印は要らなくなる（docs/LOGIN_REQUIRED.md）。
"""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from .db import AppUser, Job, Project, Video

_MARK = "tenant:"
_SEP = "|"


def project_name_for(tenant_id: uuid.UUID, label: str) -> str:
    return f"{_MARK}{tenant_id}{_SEP}{(label or '').strip()[:200]}"


def tenant_of_project(project: Project | None) -> uuid.UUID | None:
    name = (project.name if project is not None else "") or ""
    if not name.startswith(_MARK) or _SEP not in name:
        return None
    try:
        return uuid.UUID(name[len(_MARK):].split(_SEP, 1)[0])
    except ValueError:
        return None


def display_name(project: Project) -> str:
    """画面に出す名前（会社の印を外す）。"""
    name = project.name or ""
    if tenant_of_project(project) is not None:
        return name.split(_SEP, 1)[1]
    return name


def tenant_of_video(db: Session, video: Video | None) -> uuid.UUID | None:
    if video is None or video.project_id is None:
        return None
    return tenant_of_project(db.get(Project, video.project_id))


def tenant_of_job(job: Job | None) -> uuid.UUID | None:
    tid = ((job.meta_json if job is not None else None) or {}).get("tenant_id")
    try:
        return uuid.UUID(str(tid)) if tid else None
    except ValueError:
        return None


def same_tenant(owner: uuid.UUID | None, user: AppUser | None) -> bool:
    """会社の印があり、それがログインした人の会社と同じか。"""
    return owner is not None and user is not None and owner == user.tenant_id
