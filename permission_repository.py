from sqlalchemy import select
from sqlalchemy.orm import Session

from models import User, VaultFile, FilePermission


class PermissionRepository:
    """מחלקה האחראית לגישה לנתוני ההרשאות."""

    def __init__(self, session: Session):
        self.session = session

    # שליפת מזהה בעל הקובץ ללא טעינת התוכן הבינארי
    def get_file_owner_id(self, file_id: int):
        stmt = select(VaultFile.owner_id).where(
            VaultFile.id == file_id
        )
        return self.session.scalar(stmt)

    # חיפוש משתמש לפי מזהה
    def get_user_by_id(self, user_id: int):
        return self.session.get(User, user_id)

    # חיפוש משתמש לפי שם משתמש
    def get_user_by_username(self, username: str):
        stmt = select(User).where(
            User.username == username
        )
        return self.session.scalar(stmt)

    # שליפת הרשאה של משתמש לקובץ מסוים
    def get_permission(self, file_id: int, user_id: int):
        stmt = select(FilePermission).where(
            FilePermission.file_id == file_id,
            FilePermission.user_id == user_id
        )
        return self.session.scalar(stmt)

    # שליפת כל ההרשאות לקובץ כולל שמות המשתמשים
    def list_file_permissions(self, file_id: int):
        stmt = select(
            User.username,
            FilePermission.can_view,
            FilePermission.can_download,
            FilePermission.can_edit,
            FilePermission.can_delete
        ).join(
            User, User.id == FilePermission.user_id
        ).where(
            FilePermission.file_id == file_id
        )

        return [
            dict(row)
            for row in self.session.execute(stmt).mappings()
        ]

    # הוספת רשומת הרשאה
    def add_permission(self, permission: FilePermission):
        self.session.add(permission)
        self.session.flush()
        return permission

    # מחיקת רשומת הרשאה
    def delete_permission(self, permission: FilePermission):
        self.session.delete(permission)
        self.session.flush()

    # שליפת קבצים משותפים ללא התוכן הבינארי
    def list_shared_files(self, user_id: int):
        stmt = select(
            VaultFile.id.label("file_id"),
            VaultFile.original_name,
            VaultFile.folder_path,
            VaultFile.size_bytes,
            VaultFile.uploaded_at,
            User.username.label("owner_username"),
            FilePermission.can_view,
            FilePermission.can_download,
            FilePermission.can_edit,
            FilePermission.can_delete
        ).join(
            FilePermission,
            FilePermission.file_id == VaultFile.id
        ).join(
            User, User.id == VaultFile.owner_id
        ).where(
            FilePermission.user_id == user_id,
            FilePermission.can_view.is_(True),
            VaultFile.owner_id != user_id
        )

        return [
            dict(row)
            for row in self.session.execute(stmt).mappings()
        ]