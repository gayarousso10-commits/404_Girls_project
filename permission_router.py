import json
from datetime import datetime

from sqlalchemy.exc import SQLAlchemyError

from database import SessionLocal
from permission_service import (
    PermissionService,
    PermissionServiceError
)


class PermissionRequestRouter:
    """ניתוב בקשות התקשורת הקשורות להרשאות."""

    COMMANDS = {
        "GET_FILE_PERMISSIONS",
        "SHARE_FILE",
        "REVOKE_PERMISSION",
        "LIST_SHARED_FILES"
    }

    def __init__(self, session_manager, session_factory=SessionLocal):
        self.session_manager = session_manager
        self.session_factory = session_factory

    # יצירת תשובת הצלחה
    @staticmethod
    def success(data):
        return {
            "status": "success",
            "data": data
        }

    # יצירת תשובת שגיאה
    @staticmethod
    def error(code, message):
        return {
            "status": "error",
            "error_code": code,
            "message": message
        }

    # טיפול בבקשת הרשאות
    def handle(self, command, data, session_id):

        if command not in self.COMMANDS:
            return self.error(
                "UNKNOWN_COMMAND", "פקודה לא מוכרת"
            )

        # קבלת הזהות ממערכת ההתחברות בצד השרת
        actor_id = self.session_manager.get_authenticated_user_id(
            session_id
        )

        if actor_id is None:
            return self.error(
                "NOT_AUTHENTICATED", "נדרשת התחברות"
            )

        try:
            if isinstance(data, str):
                data = json.loads(data or "{}")

            if not isinstance(data, dict):
                raise ValueError("Invalid data")

            # הגדרת השדות המותרים לכל בקשה
            required_fields = {
                "GET_FILE_PERMISSIONS": {"file_id"},
                "SHARE_FILE": {
                    "file_id", "target_username", "permissions"
                },
                "REVOKE_PERMISSION": {
                    "file_id", "target_username"
                },
                "LIST_SHARED_FILES": set()
            }

            if set(data) != required_fields[command]:
                raise ValueError("Invalid fields")

            if "file_id" in data:
                if type(data["file_id"]) is not int or data["file_id"] <= 0:
                    raise ValueError("Invalid file ID")

            # פתיחת Session נפרד לכל בקשה
            with self.session_factory() as session:
                service = PermissionService(session)

                if command == "GET_FILE_PERMISSIONS":
                    permissions = service.get_file_permissions(
                        actor_id, data["file_id"]
                    )

                    return self.success({
                        "permissions": permissions
                    })

                if command == "SHARE_FILE":
                    service.share_file(
                        actor_id,
                        data["file_id"],
                        data["target_username"],
                        data["permissions"],
                        auto_commit=True
                    )

                    return self.success({"shared": True})

                if command == "REVOKE_PERMISSION":
                    revoked = service.revoke_permission(
                        actor_id,
                        data["file_id"],
                        data["target_username"],
                        auto_commit=True
                    )

                    return self.success({"revoked": revoked})

                if command == "LIST_SHARED_FILES":
                    files = service.list_shared_files(actor_id)

                    # המרת תאריכים לטקסט עבור JSON
                    for file in files:
                        if isinstance(file["uploaded_at"], datetime):
                            file["uploaded_at"] = (
                                file["uploaded_at"].isoformat()
                            )

                    return self.success({"files": files})

        except ValueError:
            return self.error(
                "INVALID_REQUEST", "נתוני הבקשה אינם תקינים"
            )

        except PermissionServiceError as exc:
            return self.error(exc.code, exc.message)

        except SQLAlchemyError:
            return self.error(
                "DATABASE_ERROR", "שגיאה בבסיס הנתונים"
            )