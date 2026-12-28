from __future__ import annotations

from datetime import datetime
from typing import Any

# מילת פקודה from/import: מייבא פונקציות שאילתה ועדכון של SQLAlchemy (מחיקת רשומות, שליפה ועדכון)
from sqlalchemy import delete, select, update
# מילת פקודה from/import: מייבא את מחלקת השגיאה הכללית של SQLAlchemy לבסיס הנתונים
from sqlalchemy.exc import SQLAlchemyError
# מילת פקודה from/import: מייבא את Session שמייצג חיבור/טרנזקציה פעילה לבסיס הנתונים
from sqlalchemy.orm import Session

from models import FilePermission, VaultFile


class FileRepository:
    """שכבת גישה לנתונים עבור VaultFile באמצעות SQLAlchemy בלבד."""

    # מילת פקודה def: מגדירה את בנאי המחלקה שמאתחל את החיבור לבסיס הנתונים ואת מודל הקובץ
    def __init__(self, session: Session, vault_file_cls: Any = VaultFile) -> None:
        self.session = session
        self.vault_file_cls = vault_file_cls

    # מילת פקודה def: מגדירה פונקציה שיוצרת רשומת קובץ חדשה ושומרת אותה זמנית בטרנזקציה
    def create_file(
        self,
        *,
        owner_id: int,
        original_name: str,
        folder_path: str,
        content: bytes,
        size_bytes: int,
    ) -> VaultFile:
        """יוצר רשומת VaultFile ומבצע flush בתוך ה-Session הפעיל."""
        record = self.vault_file_cls(
            owner_id=owner_id,
            original_name=original_name,
            folder_path=folder_path,
            content=content,
            size_bytes=size_bytes,
        )
        self.session.add(record)
        self.session.flush()
        # מילת פקודה return: מחזירה את אובייקט הקובץ שנוצר (כולל ה-id שנוצר)
        return record

    # מילת פקודה def: מגדירה פונקציה ששולפת קובץ מלא לפי מזהה כולל התוכן הבינארי שלו
    def get_file_by_id(self, file_id: int) -> VaultFile | None:
        """שולף רשומת VaultFile מלאה לפי מזהה (כולל content)."""
        # מילת פקודה return: מחזירה את רשומת הקובץ או None אם לא נמצאה
        return self.session.get(self.vault_file_cls, file_id)

    # מילת פקודה def: מגדירה פונקציה שמחזירה רשימת פרטים בסיסיים של קבצי משתמש בלי התוכן הכבד
    def list_metadata_by_owner(self, owner_id: int) -> list[dict[str, Any]]:
        """
        שולף רשימת מטא-דאטה בלבד לקבצים שבבעלות owner_id.
        אינו שולף את עמודת content (BLOB).
        """
        stmt = (
            select(
                self.vault_file_cls.id.label("file_id"),
                self.vault_file_cls.original_name,
                self.vault_file_cls.folder_path,
                self.vault_file_cls.size_bytes,
                self.vault_file_cls.uploaded_at,
            )
            .where(self.vault_file_cls.owner_id == owner_id)
            .order_by(self.vault_file_cls.id)
        )
        rows = self.session.execute(stmt).mappings().all()
        # מילת פקודה return: מחזירה רשימת מילונים עם המטא-דאטה של הקבצים
        return [dict(row) for row in rows]

    # מילת פקודה def: מגדירה פונקציה שמעדכנת שם קובץ ותאריך שינוי בלי לגעת בתוכן או ב-id
    def rename_file(self, file_id: int, new_name: str) -> VaultFile | None:
        """מעדכן original_name ו-updated_at בלבד ללא שינוי id או content."""
        record = self.get_file_by_id(file_id)
        # מילת פקודה if/return: אם הקובץ לא קיים, עוצרת ומחזירה None
        if record is None:
            return None
        record.original_name = new_name
        record.updated_at = datetime.now()
        self.session.flush()
        # מילת פקודה return: מחזירה את רשומת הקובץ המעודכנת
        return record

    # מילת פקודה def: מגדירה פונקציה שמוחקת קובץ ואת כל ההרשאות שלו באותה טרנזקציה
    def delete_file_and_permissions(self, file_id: int) -> bool:
        """מוחק את הרשאות הקובץ ואת רשומת הקובץ באותה טרנזקציה."""
        record = self.get_file_by_id(file_id)
        # מילת פקודה if/return: אם הקובץ לא קיים, עוצרת ומחזירה False
        if record is None:
            return False
        self.session.execute(
            delete(FilePermission).where(FilePermission.file_id == file_id)
        )
        self.session.delete(record)
        self.session.flush()
        # מילת פקודה return: מחזירה True כדי לציין שהמחיקה הצליחה
        return True

    # מילת פקודה def: מגדירה פונקציה שמעבירה קובץ לתיקייה לוגית אחרת ומעדכנת זמן שינוי
    def move_file(self, file_id: int, new_folder_path: str) -> VaultFile | None:
        """מעדכן תיקייה לוגית בלבד (הרחבה/תמיכה בלוגיקת תיקיות קיימת)."""
        stmt = (
            update(self.vault_file_cls)
            .where(self.vault_file_cls.id == file_id)
            .values(folder_path=new_folder_path, updated_at=datetime.now())
        )
        result = self.session.execute(stmt)
        # מילת פקודה if/return: אם לא עודכנה אף שורה (קובץ לא קיים), מחזירה None
        if result.rowcount == 0:
            return None
        self.session.flush()
        # מילת פקודה return: שולפת מחדש עם populate_existing כדי לדרוס ערכים ישנים ב-identity map
        stmt_refreshed = (
            select(self.vault_file_cls)
            .where(self.vault_file_cls.id == file_id)
            .execution_options(populate_existing=True)
        )
        return self.session.scalars(stmt_refreshed).first()

    # מילת פקודה def: מגדירה פונקציה שמבטלת שינויים פתוחים בטרנזקציה ומבלעת שגיאת DB אם קרתה
    def rollback_quietly(self) -> None:
        # מילת פקודה try: מנסה לבצע rollback על ה-Session הפעיל
        try:
            self.session.rollback()
        # מילת פקודה except/pass: אם נזרקה שגיאת SQLAlchemy בזמן ה-rollback, מתעלמת ממנה ולא מפילה את התוכנית
        except SQLAlchemyError:
            pass