from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from folder_utils import normalize_folder_path
from models import FilePermission, User, VaultFile


def get_active_users(session: Session):
    """(1) הצגת כל המשתמשים הפעילים"""
    stmt = (
        select(User.id, User.username, User.created_at)
        .where(User.is_active == True)
        .order_by(User.id)
    )
    return session.execute(stmt).all()


def get_files_by_owner(session: Session, owner_id: int):
    """(2) שמות קבצים וגודלם עבור בעלים מסוים (בדיוק 2 עמודות, ללא טעינת BLOB)"""
    stmt = (
        select(
            VaultFile.original_name,
            VaultFile.size_bytes,
        )
        .where(VaultFile.owner_id == owner_id)
        .order_by(VaultFile.id)
    )
    return session.execute(stmt).all()


def get_files_in_folder(session: Session, folder_path: str):
    """(3) הצגת קבצים בתיקייה לוגית מסוימת (ללא טעינת BLOB)"""
    normalized_path = normalize_folder_path(folder_path)
    stmt = (
        select(
            VaultFile.id,
            VaultFile.original_name,
            VaultFile.owner_id,
            VaultFile.size_bytes,
            VaultFile.uploaded_at,
        )
        .where(VaultFile.folder_path == normalized_path)
        .order_by(VaultFile.id)
    )
    return session.execute(stmt).all()


def get_users_with_download_permission(session: Session, file_id: int):
    """(4) משתמשים פעילים בעלי הרשאת הורדה לקובץ מסוים (בעל הקובץ + משותפים)"""
    owner_stmt = (
        select(User.id, User.username)
        .join(VaultFile, VaultFile.owner_id == User.id)
        .where(VaultFile.id == file_id, User.is_active == True)
    )

    shared_stmt = (
        select(User.id, User.username)
        .join(FilePermission, FilePermission.user_id == User.id)
        .where(
            FilePermission.file_id == file_id,
            FilePermission.can_download == True,
            User.is_active == True,
        )
    )

    stmt = owner_stmt.union(shared_stmt)
    return session.execute(stmt).all()


def get_viewable_files_for_user(session: Session, user_id: int):
    """(5) קבצים שמשתמש רשאי לצפות בהם (בבעלותו או עם הרשאת can_view)"""
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        return []

    stmt = (
        select(
            VaultFile.id,
            VaultFile.original_name,
            VaultFile.folder_path,
            VaultFile.size_bytes,
            VaultFile.owner_id,
        )
        .outerjoin(
            FilePermission,
            (FilePermission.file_id == VaultFile.id)
            & (FilePermission.user_id == user_id),
        )
        .where(
            or_(
                VaultFile.owner_id == user_id,
                FilePermission.can_view == True,
            )
        )
        .distinct()
        .order_by(VaultFile.id)
    )
    return session.execute(stmt).all()


def count_files_per_owner(session: Session):
    """(6) ספירת קבצים לכל בעלים (כולל משתמשים עם 0 קבצים)"""
    stmt = (
        select(
            User.id,
            User.username,
            func.count(VaultFile.id).label("file_count"),
        )
        .outerjoin(VaultFile, VaultFile.owner_id == User.id)
        .group_by(User.id, User.username)
        .order_by(User.id)
    )
    return session.execute(stmt).all()