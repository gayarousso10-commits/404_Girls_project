from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from models import FilePermission
from permission_repository import PermissionRepository


class PermissionServiceError(Exception):
    """חריגה מותאמת לשגיאות בשירות ההרשאות."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class PermissionService:
    """מחלקה האחראית ללוגיקה העסקית של ניהול ההרשאות."""

    VALID_ACTIONS = ("view", "download", "edit", "delete")

    def __init__(
        self,
        session: Session,
        repository: PermissionRepository | None = None
    ):
        self.session = session
        self.repo = repository or PermissionRepository(session)

    # בדיקה שהמשתמש קיים ופעיל
    def _require_authenticated(self, actor_user_id: int):
        if type(actor_user_id) is not int or actor_user_id <= 0:
            raise PermissionServiceError(
                "NOT_AUTHENTICATED", "נדרשת התחברות"
            )

        user = self.repo.get_user_by_id(actor_user_id)

        if user is None or not user.is_active:
            raise PermissionServiceError(
                "NOT_AUTHENTICATED", "משתמש לא פעיל או לא קיים"
            )

    # בדיקה שהמשתמש הוא בעל הקובץ
    def _require_owner(self, actor_user_id: int, file_id: int):
        self._require_authenticated(actor_user_id)

        owner_id = self.repo.get_file_owner_id(file_id)

        if owner_id is None:
            raise PermissionServiceError(
                "FILE_NOT_FOUND", "הקובץ לא נמצא"
            )

        if owner_id != actor_user_id:
            raise PermissionServiceError(
                "PERMISSION_DENIED", "הפעולה מותרת לבעל הקובץ בלבד"
            )

    # בדיקת בעלות
    def is_file_owner(self, actor_user_id: int, file_id: int):
        try:
            self._require_authenticated(actor_user_id)
        except PermissionServiceError:
            return False

        return self.repo.get_file_owner_id(file_id) == actor_user_id

    # בדיקת הרשאה לביצוע פעולה
    def has_permission(
        self, actor_user_id: int, file_id: int, action: str
    ):
        if action not in self.VALID_ACTIONS:
            return False

        try:
            self._require_authenticated(actor_user_id)
        except PermissionServiceError:
            return False

        owner_id = self.repo.get_file_owner_id(file_id)

        if owner_id is None:
            return False

        if owner_id == actor_user_id:
            return True

        permission = self.repo.get_permission(
            file_id, actor_user_id
        )

        if permission is None:
            return False

        # הרשאת הורדה, עריכה או מחיקה מחייבת גם צפייה
        return bool(
            permission.can_view
            and getattr(permission, f"can_{action}")
        )

    # הצגת הרשאות הקובץ לבעלים בלבד
    def get_file_permissions(
        self, actor_user_id: int, file_id: int
    ):
        self._require_owner(actor_user_id, file_id)

        return self.repo.list_file_permissions(file_id)

    # שיתוף קובץ עם משתמש אחר
    def share_file(
        self,
        actor_user_id: int,
        file_id: int,
        target_username: str,
        permissions: dict,
        auto_commit: bool = False
    ):
        self._require_owner(actor_user_id, file_id)

        if not isinstance(target_username, str):
            raise PermissionServiceError(
                "INVALID_REQUEST", "שם משתמש אינו תקין"
            )

        target = self.repo.get_user_by_username(
            target_username.strip()
        )

        if target is None:
            raise PermissionServiceError(
                "USER_NOT_FOUND", "המשתמש לא נמצא"
            )

        if target.id == actor_user_id:
            raise PermissionServiceError(
                "INVALID_REQUEST", "לא ניתן לשתף קובץ עם עצמך"
            )

        if self.repo.get_permission(file_id, target.id):
            raise PermissionServiceError(
                "DUPLICATE_PERMISSION", "כבר קיימת הרשאה"
            )

        allowed_flags = {
            "can_view", "can_download",
            "can_edit", "can_delete"
        }

        if (
            not isinstance(permissions, dict)
            or not set(permissions).issubset(allowed_flags)
            or any(type(value) is not bool
                   for value in permissions.values())
        ):
            raise PermissionServiceError(
                "INVALID_REQUEST", "ערכי הרשאות אינם תקינים"
            )

        can_view = permissions.get("can_view", False)
        can_download = permissions.get("can_download", False)
        can_edit = permissions.get("can_edit", False)
        can_delete = permissions.get("can_delete", False)

        if (can_download or can_edit or can_delete) and not can_view:
            raise PermissionServiceError(
                "INVALID_REQUEST", "נדרשת גם הרשאת צפייה"
            )

        permission = FilePermission(
            file_id=file_id,
            user_id=target.id,
            can_view=can_view,
            can_download=can_download,
            can_edit=can_edit,
            can_delete=can_delete
        )

        try:
            self.repo.add_permission(permission)

            if auto_commit:
                self.session.commit()

            return True

        except IntegrityError as exc:
            self.session.rollback()
            raise PermissionServiceError(
                "DATABASE_CONSTRAINT", "לא ניתן ליצור הרשאה"
            ) from exc

        except SQLAlchemyError as exc:
            self.session.rollback()
            raise PermissionServiceError(
                "DATABASE_ERROR", "שגיאה בשמירת הרשאה"
            ) from exc

    # ביטול הרשאה קיימת על ידי בעל הקובץ
    def revoke_permission(
        self,
        actor_user_id: int,
        file_id: int,
        target_username: str,
        auto_commit: bool = False
    ):
        self._require_owner(actor_user_id, file_id)

        if not isinstance(target_username, str):
            raise PermissionServiceError(
                "INVALID_REQUEST", "שם משתמש אינו תקין"
            )

        target = self.repo.get_user_by_username(
            target_username.strip()
        )

        if target is None:
            raise PermissionServiceError(
                "USER_NOT_FOUND", "המשתמש לא נמצא"
            )

        permission = self.repo.get_permission(
            file_id, target.id
        )

        if permission is None:
            return False

        try:
            self.repo.delete_permission(permission)

            if auto_commit:
                self.session.commit()

            return True

        except SQLAlchemyError as exc:
            self.session.rollback()
            raise PermissionServiceError(
                "DATABASE_ERROR", "שגיאה בביטול הרשאה"
            ) from exc

    # הצגת קבצים המשותפים למשתמש המחובר
    def list_shared_files(self, actor_user_id: int):
        self._require_authenticated(actor_user_id)

        return self.repo.list_shared_files(actor_user_id)


# מתאם לבדיקת הרשאות עבור FileService של תלמידה 2
def permission_checker(
    session: Session,
    actor_user_id: int,
    file_id: int,
    required_flag: str
):
    service = PermissionService(session)

    return service.has_permission(
        actor_user_id, file_id, required_flag
    )