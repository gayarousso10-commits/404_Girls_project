from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import FilePermission, User, VaultFile

VALID_ACTIONS = ("view", "download", "edit", "delete")


def is_file_owner(session: Session, file_id: int, user_id: int) -> bool:
    """בודקת אם המשתמש הוא הבעלים של הקובץ."""
    vault_file = session.get(VaultFile, file_id)
    return vault_file is not None and vault_file.owner_id == user_id


def grant_permission(
    session: Session,
    actor_user_id: int,
    file_id: int,
    target_user_id: int,
    can_view: bool = True,
    can_download: bool = False,
    can_edit: bool = False,
    can_delete: bool = False,
    auto_commit: bool = False,
) -> FilePermission:
    """
    מעניקה הרשאה אישית לקובץ.
    רק בעל הקובץ (actor_user_id == owner_id) רשאי להעניק הרשאה.
    מונעת הרשאה כפולה ו־FK לא קיים עם rollback במקרה של IntegrityError.
    """
    vault_file = session.get(VaultFile, file_id)
    if vault_file is None:
        raise ValueError(f"קובץ עם מזהה {file_id} לא נמצא")

    if vault_file.owner_id != actor_user_id:
        raise PermissionError("רק בעל הקובץ רשאי להעניק הרשאות")

    if target_user_id == vault_file.owner_id:
        raise ValueError("לבעל הקובץ כבר יש הרשאות מלאות ואינו זקוק לרשומת הרשאה")

    permission = FilePermission(
        file_id=file_id,
        user_id=target_user_id,
        can_view=can_view,
        can_download=can_download,
        can_edit=can_edit,
        can_delete=can_delete,
    )
    session.add(permission)
    try:
        session.flush()
        if auto_commit:
            session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ValueError(
            "לא ניתן להעניק הרשאה: הרשאה כפולה או מזהה משתמש/קובץ לא קיים"
        ) from exc
    return permission


def update_permission(
    session: Session,
    actor_user_id: int,
    file_id: int,
    target_user_id: int,
    can_view: bool | None = None,
    can_download: bool | None = None,
    can_edit: bool | None = None,
    can_delete: bool | None = None,
    auto_commit: bool = False,
) -> FilePermission:
    """מעדכנת הרשאות קיימות למשתמש על קובץ (בעלים בלבד)."""
    vault_file = session.get(VaultFile, file_id)
    if vault_file is None:
        raise ValueError(f"קובץ עם מזהה {file_id} לא נמצא")
    if vault_file.owner_id != actor_user_id:
        raise PermissionError("רק בעל הקובץ רשאי לעדכן הרשאות")

    stmt = select(FilePermission).where(
        FilePermission.file_id == file_id,
        FilePermission.user_id == target_user_id,
    )
    permission = session.scalar(stmt)
    if permission is None:
        raise ValueError("לא נמצאה הרשאה קיימת לעדכון")

    if can_view is not None:
        permission.can_view = can_view
    if can_download is not None:
        permission.can_download = can_download
    if can_edit is not None:
        permission.can_edit = can_edit
    if can_delete is not None:
        permission.can_delete = can_delete

    session.flush()
    if auto_commit:
        session.commit()
    return permission


def revoke_permission(
    session: Session,
    actor_user_id: int,
    file_id: int,
    target_user_id: int,
    auto_commit: bool = False,
) -> bool:
    """מסירה הרשאה אישית לקובץ (בעלים בלבד)."""
    vault_file = session.get(VaultFile, file_id)
    if vault_file is None:
        raise ValueError(f"קובץ עם מזהה {file_id} לא נמצא")
    if vault_file.owner_id != actor_user_id:
        raise PermissionError("רק בעל הקובץ רשאי לבטל הרשאות")

    stmt = select(FilePermission).where(
        FilePermission.file_id == file_id,
        FilePermission.user_id == target_user_id,
    )
    permission = session.scalar(stmt)
    if permission is None:
        return False

    session.delete(permission)
    session.flush()
    if auto_commit:
        session.commit()
    return True


def has_permission(
    session: Session,
    file_id: int,
    actor_user_id: int,
    action: str,
) -> bool:
    """
    בודקת האם למשתמש פעיל יש הרשאה לבצע פעולה על הקובץ:
    'view' | 'download' | 'edit' | 'delete'.
    בעל הקובץ מורשה לכל פעולה כל עוד חשבונו פעיל.
    """
    if action not in VALID_ACTIONS:
        raise ValueError(f"פעולה לא חוקית: {action}")

    user = session.get(User, actor_user_id)
    if user is None or not user.is_active:
        return False

    vault_file = session.get(VaultFile, file_id)
    if vault_file is None:
        return False

    if vault_file.owner_id == actor_user_id:
        return True

    stmt = select(FilePermission).where(
        FilePermission.file_id == file_id,
        FilePermission.user_id == actor_user_id,
    )
    permission = session.scalar(stmt)
    if permission is None:
        return False

    return bool(getattr(permission, f"can_{action}"))


def can_view(session: Session, file_id: int, actor_user_id: int) -> bool:
    return has_permission(session, file_id, actor_user_id, "view")


def can_download(session: Session, file_id: int, actor_user_id: int) -> bool:
    return has_permission(session, file_id, actor_user_id, "download")


def can_edit(session: Session, file_id: int, actor_user_id: int) -> bool:
    return has_permission(session, file_id, actor_user_id, "edit")


def can_delete(session: Session, file_id: int, actor_user_id: int) -> bool:
    return has_permission(session, file_id, actor_user_id, "delete")