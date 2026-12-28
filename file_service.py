from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Any, Callable

# מילת פקודה from/import: מייבא את select לבניית שאילתת חיפוש הרשאות
from sqlalchemy import select
# מילת פקודה from/import: מייבא את חריגת בסיס הנתונים של SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError
# מילת פקודה from/import: מייבא את Session לניהול חיבור/טרנזקציה
from sqlalchemy.orm import Session

from file_repository import FileRepository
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


class FileServiceError(Exception):
    """חריגה עסקית עם קוד שגיאה עקבי לפרוטוקול ולשירות."""

    # מילת פקודה def: מאתחלת שגיאה מותאמת עם קוד שגיאה והודעה ברורה
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# מילת פקודה def: פונקציית מתאם שמחברת את FileService לבודק ההרשאות של permission_service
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

    # מילת פקודה def: מאתחלת את השירות עם Session, ריפוזיטורי ובודק הרשאות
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

    # מילת פקודה @staticmethod/def: בודקת שיש מזהה משתמש מחובר ותקין, ואם לא זורקת שגיאת אימות
    @staticmethod
    def _require_authenticated(actor_user_id: int | None) -> int:
        # מילת פקודה if/raise: אם המשתמש לא מחובר או מזהה לא תקין, זורקת FileServiceError
        if actor_user_id is None or not isinstance(actor_user_id, int) or actor_user_id <= 0:
            raise FileServiceError("NOT_AUTHENTICATED", "נדרשת התחברות משתמש תקפה")
        # מילת פקודה return: מחזירה את מזהה המשתמש המאומת
        return actor_user_id

    # מילת פקודה @staticmethod/def: מנקה ומוודאת ששם הקובץ תקין ולא מכיל נתיבים מסוכנים
    @staticmethod
    def validate_filename(filename: str) -> str:
        # מילת פקודה if/raise: מוודאת ששם הקובץ הוא מחרוזת
        if not isinstance(filename, str):
            raise FileServiceError("INVALID_FILENAME", "שם קובץ חייב להיות מחרוזת")
        cleaned = filename.strip()
        # מילת פקודה if/raise: חוסמת שמות ריקים או "." ו-".."
        if not cleaned or cleaned in {".", ".."}:
            raise FileServiceError("INVALID_FILENAME", "שם קובץ אינו תקין")
        # מילת פקודה if/raise: חוסמת תווי הפרדת נתיב למניעת Path Traversal
        if "/" in cleaned or "\\" in cleaned:
            raise FileServiceError("INVALID_FILENAME", "שם קובץ אינו יכול להכיל מפרידי נתיב")
        safe_name = PurePosixPath(cleaned).name
        # מילת פקודה if/raise: בודקת שהשם הסופי תקין ולא ארוך מ-255 תווים
        if not safe_name or safe_name in {".", ".."} or len(safe_name) > 255:
            raise FileServiceError("INVALID_FILENAME", "שם קובץ אינו תקין או ארוך מדי")
        # מילת פקודה return: מחזירה את שם הקובץ הבטוח
        return safe_name

    # מילת פקודה @staticmethod/def: בודקת שתוכן הקובץ הוא bytes, לא ריק, עד 5 MiB ותואם לגודל המוצהר
    @staticmethod
    def validate_content(content: bytes, expected_size: int | None = None) -> tuple[bytes, int]:
        # מילת פקודה if/raise: מוודאת שהתוכן הוא טיפוס בינארי תקין
        if not isinstance(content, (bytes, bytearray, memoryview)):
            raise FileServiceError("INVALID_REQUEST", "תוכן הקובץ חייב להיות מסוג bytes")
        raw = bytes(content)
        actual_size = len(raw)

        # מילת פקודה if/raise: חוסמת קובץ ריק (0 בתים)
        if actual_size <= 0:
            raise FileServiceError("INVALID_REQUEST", "לא ניתן להעלות קובץ ריק")
        # מילת פקודה if/raise: חוסמת קובץ שחורג ממגבלת 5 MiB
        if actual_size > MAX_FILE_SIZE_BYTES:
            raise FileServiceError("FILE_TOO_LARGE", "גודל הקובץ חורג מ-5 MiB")
        # מילת פקודה if/raise: בודקת שהגודל שהובטח תואם לגודל שהתקבל בפועל
        if expected_size is not None and expected_size != actual_size:
            raise FileServiceError(
                "INVALID_REQUEST",
                "הגודל המוצהר אינו תואם למספר הבתים שהתקבלו בפועל",
            )
        # מילת פקודה return: מחזירה את הבייטים ואת הגודל שלהם
        return raw, actual_size

    # מילת פקודה def: בדיקת הרשאה ברירת מחדל (בעלות או הרשאה מתאימה בטבלת FilePermission)
    def _default_has_permission(
        self,
        session: Session,
        actor_user_id: int,
        file_id: int,
        required_flag: str,
    ) -> bool:
        """בודק בעלות על הקובץ או הרשאה מתאימה ב-FilePermission."""
        vault_file = session.get(VaultFile, file_id)
        # מילת פקודה if/return: אם הקובץ לא קיים אין הרשאה
        if vault_file is None:
            return False
        # מילת פקודה if/return: בעל הקובץ מורשה תמיד
        if vault_file.owner_id == actor_user_id:
            return True

        stmt = select(FilePermission).where(
            FilePermission.file_id == file_id,
            FilePermission.user_id == actor_user_id,
        )
        perm = session.scalars(stmt).first()
        # מילת פקודה if/return: אם אין רשומת הרשאה למשתמש אין גישה
        if perm is None:
            return False

        flag_map = {
            "view": bool(perm.can_view),
            "download": bool(perm.can_view and perm.can_download),
            "edit": bool(perm.can_view and perm.can_edit),
            "delete": bool(perm.can_view and perm.can_delete),
        }
        # מילת פקודה return: מחזירה את ההרשאה לפעולה המבוקשת או False
        return flag_map.get(required_flag, False)

    # מילת פקודה def: מפעילה את בודק ההרשאות וממירה שגיאות הרשאה לקודי FileServiceError עקביים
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

    # מילת פקודה @staticmethod/def: מחשבת האש SHA-256 לתוכן הקובץ לצורך אימות שלמות
    @staticmethod
    def compute_sha256(data: bytes) -> str:
        # מילת פקודה return: מחזירה מחרוזת הקסדצימלית של ה-SHA-256
        return hashlib.sha256(data).hexdigest()

    # מילת פקודה def: מעלה קובץ חדש אחרי אימות משתמש, שם, גודל ותיקייה, ומבצעת rollback בשגיאה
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

        # מילת פקודה try/except/raise: מנסה לנרמל את נתיב התיקייה וממירה שגיאת ערך לשגיאת שירות
        try:
            normalized_folder = normalize_folder_path(folder_path)
        except ValueError as exc:
            raise FileServiceError("INVALID_REQUEST", str(exc)) from exc

        # מילת פקודה try: מנסה ליצור את הקובץ בבסיס הנתונים ולבצע commit אם ביקשו
        try:
            record = self.repo.create_file(
                owner_id=user_id,
                original_name=safe_name,
                folder_path=normalized_folder,
                content=raw_bytes,
                size_bytes=size_bytes,
            )
            # מילת פקודה if: מבצעת commit קבוע רק אם auto_commit מופעל
            if auto_commit:
                self.session.commit()
            # מילת פקודה return: מחזירה את ה-id של הקובץ שנשמר
            return int(record.id)
        # מילת פקודה except/raise: מבטלת שינויים חלקיים רק בכשל DB ומעבירה את FileServiceError הלאה
        except FileServiceError as exc:
            if exc.code == "DATABASE_ERROR":
                self.repo.rollback_quietly()
            raise
        # מילת פקודה except/raise: מבטלת שינויים בשגיאת DB וזורקת DATABASE_ERROR
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשמירת הקובץ בבסיס הנתונים") from exc

    # מילת פקודה def: מחזירה למשתמש המחובר רשימת מטא-דאטה של הקבצים שלו בלבד
    def get_my_files(self, actor_user_id: int) -> list[dict[str, Any]]:
        """מחזיר רשימת מטא-דאטה של קבצי המשתמש המחובר בלבד (ללא content)."""
        user_id = self._require_authenticated(actor_user_id)
        # מילת פקודה try/except/raise: שולפת את הרשימה וממירה שגיאת DB ל-DATABASE_ERROR
        try:
            # מילת פקודה return: מחזירה את רשימת המטא-דאטה
            return self.repo.list_metadata_by_owner(user_id)
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשליפת רשימת הקבצים") from exc

    # מילת פקודה def: בודקת הרשאת הורדה ומחזירה קובץ כולל תוכן ו-SHA-256 לאימות
    def download_file(self, actor_user_id: int, file_id: int) -> dict[str, Any]:
        """
        מאמת התחברות, קיום קובץ ובעלות/הרשאת can_download לפני טעינת/החזרת התוכן.
        מחזיר מילון עם מטא-דאטה, תוכן ו-sha256 לאימות שלמות.
        """
        user_id = self._require_authenticated(actor_user_id)

        # מילת פקודה try: בודקת קיום קובץ והרשאה לפני החזרת התוכן
        try:
            vault_file = self.repo.get_file_by_id(file_id)
            # מילת פקודה if/raise: אם הקובץ לא נמצא זורקת FILE_NOT_FOUND
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "download", "אין הרשאה להורדת קובץ זה"
            )

            raw_bytes = bytes(vault_file.content)
            # מילת פקודה return: מחזירה מילון עם פרטי הקובץ, התוכן וה-SHA-256
            return {
                "file_id": int(vault_file.id),
                "filename": vault_file.original_name,
                "size_bytes": int(vault_file.size_bytes),
                "content": raw_bytes,
                "sha256": self.compute_sha256(raw_bytes),
            }
        # מילת פקודה except/raise: מעבירה שגיאות שירות מוכנות כפי שהן
        except FileServiceError:
            raise
        # מילת פקודה except/raise: ממירה שגיאת DB ל-DATABASE_ERROR
        except SQLAlchemyError as exc:
            raise FileServiceError("DATABASE_ERROR", "שגיאה בהורדת הקובץ") from exc

    # מילת פקודה def: משנה שם לקובץ אחרי בדיקת הרשאת edit ומבצעת rollback רק בשגיאת DB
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

        # מילת פקודה try: מאמתת קיום והרשאה ומעדכנת את שם הקובץ
        try:
            vault_file = self.repo.get_file_by_id(file_id)
            # מילת פקודה if/raise: אם הקובץ לא קיים זורקת FILE_NOT_FOUND
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "edit", "אין הרשאה לשנות שם לקובץ זה"
            )

            updated = self.repo.rename_file(file_id, cleaned_name)
            # מילת פקודה if/raise: אם העדכון לא מצא קובץ זורקת FILE_NOT_FOUND
            if updated is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            # מילת פקודה if: מבצעת commit קבוע רק אם auto_commit מופעל
            if auto_commit:
                self.session.commit()

            # מילת פקודה return: מחזירה פרטי עדכון בסיסיים של הקובץ
            return {
                "file_id": int(updated.id),
                "original_name": updated.original_name,
                "updated_at": updated.updated_at,
            }
        # מילת פקודה except/raise: מבצעת rollback רק בכשל DB ומעבירה את FileServiceError הלאה
        except FileServiceError as exc:
            if exc.code == "DATABASE_ERROR":
                self.repo.rollback_quietly()
            raise
        # מילת פקודה except/raise: מבצעת rollback בשגיאת DB וזורקת DATABASE_ERROR
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה בשינוי שם הקובץ") from exc

    # מילת פקודה def: מוחקת קובץ והרשאותיו אחרי בדיקת הרשאת delete ומבצעת rollback רק בשגיאת DB
    def delete_file(
        self,
        actor_user_id: int,
        file_id: int,
        auto_commit: bool = False,
    ) -> bool:
        """עדיפות 2: מוחק קובץ והרשאותיו באותה טרנזקציה לאחר בדיקת בעלות או can_delete."""
        user_id = self._require_authenticated(actor_user_id)

        # מילת פקודה try: מאמתת קיום והרשאה ומוחקת את הקובץ ואת הרשאותיו
        try:
            vault_file = self.repo.get_file_by_id(file_id)
            # מילת פקודה if/raise: אם הקובץ לא קיים זורקת FILE_NOT_FOUND
            if vault_file is None:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            self._check_permission_or_raise(
                user_id, file_id, "delete", "אין הרשאה למחוק קובץ זה"
            )

            deleted = self.repo.delete_file_and_permissions(file_id)
            # מילת פקודה if/raise: אם המחיקה לא מצאה קובץ זורקת FILE_NOT_FOUND
            if not deleted:
                raise FileServiceError("FILE_NOT_FOUND", "הקובץ המבוקש לא נמצא")

            # מילת פקודה if: מבצעת commit קבוע רק אם auto_commit מופעל
            if auto_commit:
                self.session.commit()
            # מילת פקודה return: מחזירה True אם המחיקה הצליחה
            return True
        # מילת פקודה except/raise: מבצעת rollback רק בכשל DB ומעבירה את FileServiceError הלאה
        except FileServiceError as exc:
            if exc.code == "DATABASE_ERROR":
                self.repo.rollback_quietly()
            raise
        # מילת פקודה except/raise: מבצעת rollback בשגיאת DB וזורקת DATABASE_ERROR
        except SQLAlchemyError as exc:
            self.repo.rollback_quietly()
            raise FileServiceError("DATABASE_ERROR", "שגיאה במחיקת הקובץ") from exc