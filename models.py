
from datetime import datetime

from sqlalchemy import (
    Column, Integer, String, Boolean,
    DateTime, LargeBinary, ForeignKey, UniqueConstraint
)
from sqlalchemy.orm import relationship

from database import Base



class User(Base):
    """מחלקה המייצגת משתמש במערכת הכספת."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    files = relationship("VaultFile", back_populates="owner")
    permissions = relationship("FilePermission", back_populates="user")


class VaultFile(Base):
    """מחלקה המייצגת קובץ השמור בכספת."""

    __tablename__ = "files"

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    original_name = Column(String(255), nullable=False)
    folder_path = Column(String(500), nullable=False, default="/")
    content = Column(LargeBinary, nullable=False)
    size_bytes = Column(Integer, nullable=False)
    uploaded_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, onupdate=datetime.now)

    owner = relationship("User", back_populates="files")
    permissions = relationship(
        "FilePermission",
        back_populates="file",
        cascade="all, delete-orphan"
    )




class FilePermission(Base):
    """מחלקה המייצגת הרשאות של משתמש לקובץ."""

    __tablename__ = "file_permissions"

    id = Column(Integer, primary_key=True)  # מזהה ייחודי של ההרשאה

    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"), nullable=False)  # מזהה הקובץ
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)  # מזהה מקבל ההרשאה

    can_view = Column(Boolean, default=False, nullable=False)  # הרשאת צפייה
    can_download = Column(Boolean, default=False, nullable=False)  # הרשאת הורדה
    can_edit = Column(Boolean, default=False, nullable=False)  # הרשאת עריכה
    can_delete = Column(Boolean, default=False, nullable=False)  # הרשאת מחיקה

    granted_at = Column(DateTime, default=datetime.now, nullable=False)  # זמן הענקת ההרשאה

    __table_args__ = (
        UniqueConstraint("file_id", "user_id", name="uq_file_user"),  # מניעת הרשאות כפולות
    )

    file = relationship("VaultFile", back_populates="permissions")  # קשר לקובץ
    user = relationship("User", back_populates="permissions")  # קשר למשתמש
