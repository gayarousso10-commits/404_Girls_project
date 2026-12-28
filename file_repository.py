from __future__ import annotations

from datetime import datetime
from typing import Any

# מילת פקודה from/import: מייבא פונקציות שאילתה, צבירה ועדכון של SQLAlchemy
from sqlalchemy import asc, delete, desc, func, or_, select, update
# מילת פקודה from/import: מייבא את מחלקת השגיאה הכללית של SQLAlchemy לבסיס הנתונים
from sqlalchemy.exc import SQLAlchemyError
# מילת פקודה from/import: מייבא את Session שמייצג חיבור/טרנזקציה פעילה לבסיס הנתונים
from sqlalchemy.orm import Session

from models import FilePermission, VaultFile

ALLOWED_SORT_FIELDS = {
    "id": "id",
    "name": "original_name",
    "folder": "folder_path",
    "size": "size_bytes",
    "uploaded_at": "uploaded_at",
    "updated_at": "updated_at",
}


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

    def get_file_metadata_by_id(self, file_id: int) -> dict[str, Any] | None:
        """שולף מטא-דאטה מורחבת לקובץ אחד לפי מזהה ללא טעינת עמודת content (BLOB)."""
        stmt = (
            select(
                self.vault_file_cls.id.label("file_id"),
                self.vault_file_cls.owner_id,
                self.vault_file_cls.original_name,
                self.vault_file_cls.folder_path,
                self.vault_file_cls.size_bytes,
                self.vault_file_cls.uploaded_at,
                self.vault_file_cls.updated_at,
            )
            .where(self.vault_file_cls.id == file_id)
        )
        row = self.session.execute(stmt).mappings().one_or_none()
        if row is None:
            return None
        return dict(row)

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

    def search_and_sort_metadata(
        self,
        *,
        owner_id: int,
        shared_file_ids: list[int] | None = None,
        query_text: str | None = None,
        folder_path: str | None = None,
        sort_by: str = "uploaded_at",
        sort_dir: str = "desc",
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """
        עדיפות 3: חיפוש, סינון ומיון קבצים על מטא-דאטה בלבד (ללא content BLOB).
        """
        sort_attr = ALLOWED_SORT_FIELDS.get(sort_by, "uploaded_at")
        sort_col = getattr(self.vault_file_cls, sort_attr)
        order_expr = desc(sort_col) if sort_dir == "desc" else asc(sort_col)

        stmt = select(
            self.vault_file_cls.id.label("file_id"),
            self.vault_file_cls.owner_id,
            self.vault_file_cls.original_name,
            self.vault_file_cls.folder_path,
            self.vault_file_cls.size_bytes,
            self.vault_file_cls.uploaded_at,
            self.vault_file_cls.updated_at,
        )

        if shared_file_ids:
            stmt = stmt.where(
                or_(
                    self.vault_file_cls.owner_id == owner_id,
                    self.vault_file_cls.id.in_(shared_file_ids),
                )
            )
        else:
            stmt = stmt.where(self.vault_file_cls.owner_id == owner_id)

        if folder_path is not None:
            stmt = stmt.where(self.vault_file_cls.folder_path == folder_path)

        if query_text:
            escaped = (
                query_text.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            stmt = stmt.where(
                self.vault_file_cls.original_name.ilike(f"%{escaped}%", escape="\\")
            )

        stmt = (
            stmt.order_by(order_expr, self.vault_file_cls.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = self.session.execute(stmt).mappings().all()
        return [dict(row) for row in rows]

    def get_storage_stats_by_owner(self, owner_id: int) -> dict[str, Any]:
        """עדיפות 3: מחשב סך קבצים, סך בתים ופילוח לפי תיקייה לוגית עבור owner_id."""
        summary_stmt = select(
            func.count(self.vault_file_cls.id).label("total_files"),
            func.coalesce(func.sum(self.vault_file_cls.size_bytes), 0).label("total_bytes"),
        ).where(self.vault_file_cls.owner_id == owner_id)

        folder_stmt = (
            select(
                self.vault_file_cls.folder_path.label("folder_path"),
                func.count(self.vault_file_cls.id).label("file_count"),
                func.coalesce(func.sum(self.vault_file_cls.size_bytes), 0).label("total_bytes"),
            )
            .where(self.vault_file_cls.owner_id == owner_id)
            .group_by(self.vault_file_cls.folder_path)
            .order_by(self.vault_file_cls.folder_path.asc())
        )

        summary = self.session.execute(summary_stmt).mappings().one()
        folders = self.session.execute(folder_stmt).mappings().all()

        return {
            "total_files": int(summary["total_files"] or 0),
            "total_bytes": int(summary["total_bytes"] or 0),
            "by_folder": [
                {
                    "folder_path": row["folder_path"],
                    "file_count": int(row["file_count"] or 0),
                    "total_bytes": int(row["total_bytes"] or 0),
                }
                for row in folders
            ],
        }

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
        stmt_refreshed = (
            select(self.vault_file_cls)
            .where(self.vault_file_cls.id == file_id)
            .execution_options(populate_existing=True)
        )
        return self.session.scalars(stmt_refreshed).first()

    def rollback_quietly(self) -> None:
        try:
            self.session.rollback()
        except SQLAlchemyError:
            pass