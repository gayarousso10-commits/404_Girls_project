from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from folder_utils import normalize_folder_path
from models import VaultFile
from permission_operations import can_download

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
    owner_id: int,
    source_path: str | Path,
    folder_path: str = "/",
    auto_commit: bool = False,
    vault_file_cls: Any = VaultFile,
) -> VaultFile:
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


def download_file(
    session: Session,
    file_id: int,
    actor_user_id: int,
    output_path: str | Path | None = None,
    vault_file_cls: Any = VaultFile,
) -> bytes:
    """
    מאמת בעלות או הרשאת can_download בצד השרת ומחזיר את תוכן ה-BLOB כ-bytes.
    אם ניתן output_path, כותב את הבתים לקובץ במצב 'wb'.
    """
    vault_file = session.get(vault_file_cls, file_id)
    if vault_file is None:
        raise LookupError(f"קובץ עם מזהה {file_id} לא נמצא")

    if not can_download(session, file_id, actor_user_id):
        raise PermissionError(f"למשתמש {actor_user_id} אין הרשאת הורדה לקובץ {file_id}")

    blob_bytes = bytes(vault_file.content)
    if output_path is not None:
        Path(output_path).write_bytes(blob_bytes)

    return blob_bytes


def rename_file(
    session: Session,
    file_id: int,
    new_name: str,
    auto_commit: bool = False,
    vault_file_cls: Any = VaultFile,
) -> VaultFile:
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
    file_id: int,
    new_folder_path: str,
    auto_commit: bool = False,
    vault_file_cls: Any = VaultFile,
) -> VaultFile:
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


def list_files_in_folder(
    session: Session,
    folder_path: str,
    vault_file_cls: Any = VaultFile,
) -> list[VaultFile]:
    """שולף את כל הקבצים בתיקייה לוגית מסוימת (לאחר נרמול folder_path)."""
    normalized_folder = normalize_folder_path(folder_path)
    stmt = (
        select(vault_file_cls)
        .where(vault_file_cls.folder_path == normalized_folder)
        .order_by(vault_file_cls.id)
    )
    return list(session.scalars(stmt).all())


def delete_file(
    session: Session,
    file_id: int,
    auto_commit: bool = False,
    vault_file_cls: Any = VaultFile,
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