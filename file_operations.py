from __future__ import annotations

from pathlib import Path
from typing import Any
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from folder_utils import normalize_folder_path

try:
    from permission_operations import can_download as _external_can_download
except ImportError:
    _external_can_download = None

MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MiB


def validate_file_bytes(data: bytes) -> int:
    """מוודא שהתוכן הבינארי אינו ריק ואינו חורג מ-5 MiB. מחזיר את הגודל בבתים."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("תוכן הקובץ חייב להיות מסוג bytes")

    size = len(data)
    if size <= 0:
        raise ValueError("לא ניתן להעלות קובץ ריק (0 בתים)")
    if size > MAX_FILE_SIZE_BYTES:
        raise ValueError(f"גודל הקובץ ({size} בתים) חורג מהמגבלה המותרת (5 MiB)")

    return size


def upload_file(
    session: Session,
    vault_file_cls: Any,
    owner_id: int,
    source_path: str | Path,
    folder_path: str = "/",
    auto_commit: bool = False,
):
    """
    קורא קובץ מקומי כ-bytes (ללא שמירת תיקיות פיזיות בשרת),
    מאמת גודל (0 < size <= 5 MiB), מנרמל נתיב לוגי ויוצר רשומת VaultFile.
    """
    path_obj = Path(source_path)
    if not path_obj.is_file():
        raise FileNotFoundError(f"הקובץ לא נמצא: {path_obj}")

    raw_bytes = path_obj.read_bytes()
    size_bytes = validate_file_bytes(raw_bytes)
    normalized_folder = normalize_folder_path(folder_path)

    vault_file = vault_file_cls(
        owner_id=owner_id,
        original_name=path_obj.name,
        folder_path=normalized_folder,
        content=raw_bytes,
        size_bytes=size_bytes,
    )

    try:
        session.add(vault_file)
        session.flush()
        if auto_commit:
            session.commit()
        return vault_file
    except SQLAlchemyError:
        session.rollback()
        raise


def _fallback_can_download(
    session: Session,
    file_permission_cls: Any | None,
    vault_file: Any,
    actor_user_id: int,
) -> bool:
    """בדיקת גיבוי מקומית אם permission_operations אינו מיובא."""
    if vault_file.owner_id == actor_user_id:
        return True

    if file_permission_cls is None:
        return False

    stmt = select(file_permission_cls).where(
        file_permission_cls.file_id == vault_file.id,
        file_permission_cls.user_id == actor_user_id,
    )
    perm = session.execute(stmt).scalar_one_or_none()
    return bool(perm is not None and getattr(perm, "can_download", False))


def download_file(
    session: Session,
    vault_file_cls: Any,
    file_id: int,
    actor_user_id: int,
    file_permission_cls: Any | None = None,
    output_path: str | Path | None = None,
) -> bytes:
    """
    מאמת הרשאת הורדה דרך permission_operations.can_download ומחזיר את תוכן ה-BLOB כ-bytes.
    אם ניתן output_path, כותב את הבתים לקובץ במצב 'wb'.
    """
    vault_file = session.get(vault_file_cls, file_id)
    if vault_file is None:
        raise LookupError(f"קובץ עם מזהה {file_id} לא נמצא")

    if _external_can_download is not None:
        allowed = _external_can_download(session, file_id, actor_user_id)
    else:
        allowed = _fallback_can_download(session, file_permission_cls, vault_file, actor_user_id)

    if not allowed:
        raise PermissionError(f"למשתמש {actor_user_id} אין הרשאת הורדה לקובץ {file_id}")

    blob_bytes = bytes(vault_file.content)
    if output_path is not None:
        Path(output_path).write_bytes(blob_bytes)

    return blob_bytes


def rename_file(
    session: Session,
    vault_file_cls: Any,
    file_id: int,
    new_name: str,
    auto_commit: bool = False,
):
    """מעדכן את original_name של הקובץ."""
    cleaned_name = new_name.strip() if new_name else ""
    if not cleaned_name:
        raise ValueError("שם הקובץ החדש אינו יכול להיות ריק")

    vault_file = session.get(vault_file_cls, file_id)
    if vault_file is None:
        raise LookupError(f"קובץ עם מזהה {file_id} לא נמצא")

    try:
        vault_file.original_name = cleaned_name
        session.flush()
        if auto_commit:
            session.commit()
        return vault_file
    except SQLAlchemyError:
        session.rollback()
        raise


def move_file(
    session: Session,
    vault_file_cls: Any,
    file_id: int,
    new_folder_path: str,
    auto_commit: bool = False,
):
    """מעביר קובץ לתיקייה לוגית אחרת על ידי עדכון folder_path בלבד."""
    normalized_folder = normalize_folder_path(new_folder_path)
    vault_file = session.get(vault_file_cls, file_id)
    if vault_file is None:
        raise LookupError(f"קובץ עם מזהה {file_id} לא נמצא")

    try:
        vault_file.folder_path = normalized_folder
        session.flush()
        if auto_commit:
            session.commit()
        return vault_file
    except SQLAlchemyError:
        session.rollback()
        raise


def delete_file(
    session: Session,
    vault_file_cls: Any,
    file_id: int,
    auto_commit: bool = False,
) -> bool:
    """מוחק רשומת קובץ מ-VaultFile ומחזיר True אם נמחקה."""
    vault_file = session.get(vault_file_cls, file_id)
    if vault_file is None:
        return False

    try:
        session.delete(vault_file)
        session.flush()
        if auto_commit:
            session.commit()
        return True
    except SQLAlchemyError:
        session.rollback()
        raise