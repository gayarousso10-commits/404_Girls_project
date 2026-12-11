from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from models import FilePermission, VaultFile


class FileRepository:
    """שכבת גישה לנתונים עבור VaultFile באמצעות SQLAlchemy בלבד."""

    def __init__(self, session: Session, vault_file_cls: Any = VaultFile) -> None:
        self.session = session
        self.vault_file_cls = vault_file_cls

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
        return record

    def get_file_by_id(self, file_id: int) -> VaultFile | None:
        """שולף רשומת VaultFile מלאה לפי מזהה (כולל content)."""
        return self.session.get(self.vault_file_cls, file_id)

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
        return [dict(row) for row in rows]

    def rename_file(self, file_id: int, new_name: str) -> VaultFile | None:
        """מעדכן original_name ו-updated_at בלבד ללא שינוי id או content."""
        record = self.get_file_by_id(file_id)
        if record is None:
            return None
        record.original_name = new_name
        record.updated_at = datetime.now()
        self.session.flush()
        return record

    def delete_file_and_permissions(self, file_id: int) -> bool:
        """מוחק את הרשאות הקובץ ואת רשומת הקובץ באותה טרנזקציה."""
        record = self.get_file_by_id(file_id)
        if record is None:
            return False
        self.session.execute(
            delete(FilePermission).where(FilePermission.file_id == file_id)
        )
        self.session.delete(record)
        self.session.flush()
        return True

    def move_file(self, file_id: int, new_folder_path: str) -> VaultFile | None:
        """מעדכן תיקייה לוגית בלבד (הרחבה/תמיכה בלוגיקת תיקיות קיימת)."""
        stmt = (
            update(self.vault_file_cls)
            .where(self.vault_file_cls.id == file_id)
            .values(folder_path=new_folder_path, updated_at=datetime.now())
        )
        result = self.session.execute(stmt)
        if result.rowcount == 0:
            return None
        self.session.flush()
        return self.get_file_by_id(file_id)

    def rollback_quietly(self) -> None:
        try:
            self.session.rollback()
        except SQLAlchemyError:
            pass