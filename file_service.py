from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from file_repository import FileRepository
from folder_utils import normalize_folder_path
from models import FilePermission, VaultFile
from permission_operations import has_permission

MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MiB


class FileServiceError(Exception):
    """חריגה עסקית עם קוד שגיאה עקבי לפרוטוקול ולשירות."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def permission_checker_from_operations(
    session: Session,
    actor_user_id: int,
    file_id: int,
    required_flag: str,
) -> bool:
    """מתאם בין FileService לבין has_permission"""
    return bool(has_permission(session, file_id, actor_user_id, required_flag))


class FileService:
    """שכבת לוגיקה עסקית לניהול קבצים"""

    def __init__(
        self,
        session: Session,
        repository: FileRepository | None = None,
        permission_checker: Callable[[Session, int, int, str], bool] | None = None,
    ) -> None:
        self.session = session
        self.repo = repository or FileRepository(session)
        self.permission_checker = permission_checker or self._default_has_permission

    @staticmethod
    def _require_authenticated(actor_user_id: int | None) -> int:
        if actor_user_id is None or not isinstance(actor_user_id, int) or actor_user_id <= 0:
            raise FileServiceError("NOT_AUTHENTICATED", "נדרשת התחברות משתמש תקפה")
        return actor_user_id

    @staticmethod
    def validate_filename(filename: str) -> str:
        if not isinstance(filename, str):
            raise FileServiceError("INVALID_FILENAME", "שם קובץ חייב להיות מחרוזת")
        cleaned = filename.strip()
        if not cleaned or cleaned in {".", ".."}:
            raise FileServiceError("INVALID_FILENAME", "שם קובץ אינו תקין")
        if "/" in cleaned or "\\" in cleaned:
            raise FileServiceError("INVALID_FILENAME", "שם קובץ אינו יכול להכיל מפרידי נתיב")
        safe_name = PurePosixPath(cleaned).name
        if not safe_name or safe_name in {".", ".."} or len(safe_name) > 255:
            raise FileServiceError("INVALID_FILENAME", "שם קובץ אינו תקין או ארוך מדי")
        return safe_name

    @staticmethod
    def validate_content(content: bytes, expected_size: int | None = None) -> tuple[bytes, int]:
        if not isinstance(content, (bytes, bytearray, memoryview)):
            raise FileServiceError("INVALID_REQUEST", "תוכן הקובץ חייב להיות מסוג bytes")
        raw = bytes(content)
        actual_size = len(raw)

        if actual_size <= 0:
            raise FileServiceError("INVALID_REQUEST", "לא ניתן להעלות קובץ ריק")
        if actual_size > MAX_FILE_SIZE_BYTES:
            raise FileServiceError("FILE_TOO_LARGE", "גודל הקובץ חורג מ-5 MiB")
        if expected_size is not None and expected_size != actual_size:
            raise FileServiceError(
                "INVALID_REQUEST",
                "הגודל המוצהר אינו תואם למספר הבתים שהתקבלו בפועל",
            )
        return raw, actual_size

    def _default_has_permission(
        self,
        session: Session,
        actor_user_id: int,
        file_id: int,
        required_flag: str,
    ) -> bool:
        """בודק בעלות על הקובץ או הרשאה מתאימה ב-FilePermission."""
        vault_file = session.get(VaultFile, file_id)
        if vault_file is None:
            return False
        if vault_file.owner_id == actor_user_id:
            return True

        stmt = select(FilePermission).where(
            FilePermission.file_id == file_id,
            FilePermission.user_id == actor_user_id,
        )
        perm = session.scalars(stmt).first()
        if perm is None:
            return False

        flag_map = {
            "download": bool(perm.can_download),
            "edit": bool(perm.can_edit),
            "delete": bool(perm.can_delete),
        }
        return flag_map.get(required_flag, False)

    @staticmethod
    def compute_sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def upload_file(
        self,
        actor_user_id: int,
        filename: str,
        content: bytes,
        folder_path: str = "/",
        expected_size: int | None = None,
        auto_commit: bool = False,
    ) -> int:
        """
        מעלה קובץ כ-BLOB בתיקייה לוגית ומחזיר file_id חדש.
        מונע יצירת רשומה חלקית במקרה של שגיאה או ניתוק.
        """
        user_id = self._require_authenticated(actor_user_id)
        safe_name = self.validate_filename(filename)
        raw_bytes, size_bytes = self.validate_content(content, expected_size=expected_size)

        try:
            normalized_folder = normalize_folder_path(folder_path)
        except ValueError as exc:
            raise FileServiceError("INVALID_REQUEST", str(exc)) from exc

        try:
            record = self.repo.create_file(
                owner_id=user_id,
                original_name=safe_name,
                folder_path=normalized_folder,
                content=raw_bytes,
                size_bytes=size_bytes,
            )
            if auto_commit:
                self.session.commit()
            return int(record.id)
        except FileServiceError:
            self.repo.rollback_quietly()
            raise
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשמירת הקובץ בבסיס הנתונים") from exc

    def get_my_files(self, actor_user_id: int) -> list[dict[str, Any]]:
        """מחזיר רשימת מטא-דאטה של קבצי המשתמש המחובר בלבד (ללא content)."""
        user_id = self._require_authenticated(actor_user_id)
        try:
            return self.repo.list_metadata_by_owner(user_id)
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשליפת רשימת הקבצים") from exc

    def download_file(self, actor_user_id: int, file_id: int) -> dict[str, Any]:
        """
        מאמת התחברות, קיום קובץ ובעלות/הרשאת can_download לפני טעינת/החזרת התוכן.
        מחזיר מילון עם מטא-דאטה, תוכן ו-sha256 לאימות שלמות.
        """
        user_id = self._require_authenticated(actor_user_id)

        try:
            vault_file = self.repo.get_file_by_id(file_id)
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            if not self.permission_checker(self.session, user_id, file_id, "download"):
                raise FileServiceError("PERMISSION_DENIED", "אין הרשאה להורדת קובץ זה")

            raw_bytes = bytes(vault_file.content)
            return {
                "file_id": int(vault_file.id),
                "filename": vault_file.original_name,
                "size_bytes": int(vault_file.size_bytes),
                "content": raw_bytes,
                "sha256": self.compute_sha256(raw_bytes),
            }
        except FileServiceError:
            raise
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בהורדת הקובץ") from exc

    def rename_file(
        self,
        actor_user_id: int,
        file_id: int,
        new_name: str,
        auto_commit: bool = False,
    ) -> dict[str, Any]:
        """עדיפות 2: משנה שם ותאריך שינוי בלבד לאחר בדיקת בעלות או can_edit."""
        user_id = self._require_authenticated(actor_user_id)
        cleaned_name = self.validate_filename(new_name)

        try:
            vault_file = self.repo.get_file_by_id(file_id)
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            if not self.permission_checker(self.session, user_id, file_id, "edit"):
                raise FileServiceError("PERMISSION_DENIED", "אין הרשאה לשנות שם לקובץ זה")

            updated = self.repo.rename_file(file_id, cleaned_name)
            if updated is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            if auto_commit:
                self.session.commit()

            return {
                "file_id": int(updated.id),
                "original_name": updated.original_name,
                "updated_at": updated.updated_at,
            }
        except FileServiceError:
            self.repo.rollback_quietly()
            raise
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשינוי שם הקובץ") from exc

    def delete_file(
        self,
        actor_user_id: int,
        file_id: int,
        auto_commit: bool = False,
    ) -> bool:
        """עדיפות 2: מוחק קובץ והרשאותיו באותה טרנזקציה לאחר בדיקת בעלות או can_delete."""
        user_id = self._require_authenticated(actor_user_id)

        try:
            vault_file = self.repo.get_file_by_id(file_id)
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            if not self.permission_checker(self.session, user_id, file_id, "delete"):
                raise FileServiceError("PERMISSION_DENIED", "אין הרשאה למחוק קובץ זה")

            deleted = self.repo.delete_file_and_permissions(file_id)
            if not deleted:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            if auto_commit:
                self.session.commit()
            return True
        except FileServiceError:
            self.repo.rollback_quietly()
            raise
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה במחיקת הקובץ") from exc