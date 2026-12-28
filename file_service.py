from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from file_repository import ALLOWED_SORT_FIELDS, FileRepository
from folder_utils import normalize_folder_path
from models import FilePermission, VaultFile

try:
    from permission_service import (
        PermissionService as _ExternalPermissionService,
        PermissionServiceError as _ExternalPermissionServiceError,
        permission_checker as _external_permission_checker,
    )
except ImportError:  # pragma: no cover
    _ExternalPermissionService = None  # type: ignore[assignment]
    _ExternalPermissionServiceError = None  # type: ignore[assignment]
    _external_permission_checker = None  # type: ignore[assignment]

MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_SEARCH_QUERY_LEN = 128
MAX_SEARCH_LIMIT = 500


class FileServiceError(Exception):
    """חריגה עסקית עם קוד שגיאה עקבי לפרוטוקול ולשירות."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def permission_checker_from_service(
    session: Session,
    actor_user_id: int,
    file_id: int,
    required_flag: str,
) -> bool:
    """מתאם בין FileService לבין PermissionService/permission_checker של תלמידה 3."""
    if _external_permission_checker is not None:
        return bool(
            _external_permission_checker(session, actor_user_id, file_id, required_flag)
        )
    if _ExternalPermissionService is not None:
        return bool(
            _ExternalPermissionService(session).has_permission(
                actor_user_id, file_id, required_flag
            )
        )
    raise FileServiceError("DATABASE_ERROR", "מודול ההרשאות אינו זמין")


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
        self.permission_checker = (
            permission_checker
            or _external_permission_checker
            or self._default_has_permission
        )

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
            "view": bool(perm.can_view),
            "download": bool(perm.can_view and perm.can_download),
            "edit": bool(perm.can_view and perm.can_edit),
            "delete": bool(perm.can_view and perm.can_delete),
        }
        return flag_map.get(required_flag, False)

    def _check_permission_or_raise(
        self,
        actor_user_id: int,
        file_id: int,
        required_flag: str,
        denied_message: str,
    ) -> None:
        try:
            allowed = bool(
                self.permission_checker(self.session, actor_user_id, file_id, required_flag)
            )
        except FileServiceError:
            raise
        except Exception as exc:
            if (
                _ExternalPermissionServiceError is not None
                and isinstance(exc, _ExternalPermissionServiceError)
            ):
                code = getattr(exc, "code", "PERMISSION_DENIED")
                if code == "NOT_AUTHENTICATED":
                    raise FileServiceError("NOT_AUTHENTICATED", str(exc)) from exc
                if code == "FILE_NOT_FOUND":
                    raise FileServiceError("FILE_NOT_FOUND", str(exc)) from exc
                raise FileServiceError("PERMISSION_DENIED", denied_message) from exc
            raise

        if not allowed:
            raise FileServiceError("PERMISSION_DENIED", denied_message)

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
        except FileServiceError as exc:
            if exc.code == "DATABASE_ERROR":
                self.repo.rollback_quietly()
            raise
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשמירת הקובץ בבסיס הנתונים") from exc

    def get_my_files(self, actor_user_id: int) -> list[dict[str, Any]]:
        user_id = self._require_authenticated(actor_user_id)
        try:
            return self.repo.list_metadata_by_owner(user_id)
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשליפת רשימת הקבצים") from exc

    def search_and_sort_files(
        self,
        actor_user_id: int,
        *,
        query_text: str | None = None,
        folder_path: str | None = None,
        sort_by: str = "uploaded_at",
        sort_dir: str = "desc",
        include_shared: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """עדיפות 3: חיפוש, סינון ומיון קבצים עם אכיפת הרשאות וללא BLOB."""
        user_id = self._require_authenticated(actor_user_id)

        cleaned_query: str | None = None
        if query_text is not None:
            if not isinstance(query_text, str):
                raise FileServiceError("INVALID_REQUEST", "מחרוזת חיפוש חייבת להיות מחרוזת")
            stripped = query_text.strip()
            if len(stripped) > MAX_SEARCH_QUERY_LEN:
                raise FileServiceError("INVALID_REQUEST", "מחרוזת החיפוש ארוכה מדי")
            cleaned_query = stripped or None

        normalized_folder: str | None = None
        if folder_path is not None:
            try:
                normalized_folder = normalize_folder_path(folder_path)
            except ValueError as exc:
                raise FileServiceError("INVALID_REQUEST", str(exc)) from exc

        if sort_by not in ALLOWED_SORT_FIELDS:
            raise FileServiceError("INVALID_REQUEST", "שדה מיון אינו נתמך")
        direction = sort_dir.strip().lower()
        if direction not in {"asc", "desc"}:
            raise FileServiceError("INVALID_REQUEST", "כיוון מיון חייב להיות asc או desc")

        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0 or limit > MAX_SEARCH_LIMIT:
            raise FileServiceError("INVALID_REQUEST", "ערך limit אינו תקין")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise FileServiceError("INVALID_REQUEST", "ערך offset אינו תקין")

        shared_ids: list[int] | None = None
        try:
            if include_shared:
                stmt = select(FilePermission.file_id).where(
                    FilePermission.user_id == user_id,
                    FilePermission.can_view.is_(True),
                )
                shared_ids = [int(fid) for fid in self.session.scalars(stmt).all()]

            return self.repo.search_and_sort_metadata(
                owner_id=user_id,
                shared_file_ids=shared_ids,
                query_text=cleaned_query,
                folder_path=normalized_folder,
                sort_by=sort_by,
                sort_dir=direction,
                limit=limit,
                offset=offset,
            )
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בחיפוש ומיון הקבצים") from exc

    def get_file_details(self, actor_user_id: int, file_id: int) -> dict[str, Any]:
        """עדיפות 3: מחזיר פרטי מטא-דאטה מורחבים לקובץ לאחר בדיקת בעלות או הרשאת צפייה."""
        user_id = self._require_authenticated(actor_user_id)
        if not isinstance(file_id, int) or isinstance(file_id, bool) or file_id <= 0:
            raise FileServiceError("INVALID_REQUEST", "מזהה קובץ אינו תקין")

        try:
            meta = self.repo.get_file_metadata_by_id(file_id)
            if meta is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "view", "אין הרשאה לצפות בפרטי קובץ זה"
            )
            return meta
        except FileServiceError:
            raise
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשליפת פרטי הקובץ") from exc

    def get_storage_stats(self, actor_user_id: int) -> dict[str, Any]:
        """עדיפות 3: מחזיר סטטיסטיקת אחסון של המשתמש המחובר."""
        user_id = self._require_authenticated(actor_user_id)
        try:
            stats = self.repo.get_storage_stats_by_owner(user_id)
            return {"owner_id": user_id, **stats}
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בחישוב סטטיסטיקת האחסון") from exc

    def download_file(self, actor_user_id: int, file_id: int) -> dict[str, Any]:
        user_id = self._require_authenticated(actor_user_id)

        try:
            vault_file = self.repo.get_file_by_id(file_id)
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "download", "אין הרשאה להורדת קובץ זה"
            )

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
        user_id = self._require_authenticated(actor_user_id)
        cleaned_name = self.validate_filename(new_name)

        try:
            vault_file = self.repo.get_file_by_id(file_id)
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "edit", "אין הרשאה לשנות שם לקובץ זה"
            )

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
        except FileServiceError as exc:
            if exc.code == "DATABASE_ERROR":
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
        user_id = self._require_authenticated(actor_user_id)

        try:
            vault_file = self.repo.get_file_by_id(file_id)
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "delete", "אין הרשאה למחוק קובץ זה"
            )

            deleted = self.repo.delete_file_and_permissions(file_id)
            if not deleted:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            if auto_commit:
                self.session.commit()
            return True
        except FileServiceError as exc:
            if exc.code == "DATABASE_ERROR":
                self.repo.rollback_quietly()
            raise
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה במחיקת הקובץ") from exc