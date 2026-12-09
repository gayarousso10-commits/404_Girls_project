"""
בדיקות יחידה (pytest) עבור תפקיד תלמיד 2 – ניהול קבצים ותיקיות לוגיות בכספת הקבצים.
מכסה:
1. נרמול נתיבי תיקיות לוגיים (folder_utils.normalize_folder_path).
2. בדיקות תקינות תוכן ומגבלות גודל (קובץ ריק 0 בתים וקובץ מעל 5 MiB).
3. פעולות CRUD מלאות: העלאת BLOB, הורדה ואימות זהות בתים, שינוי שם, העברת תיקייה ומחיקה.
4. בדיקת השפעת מחיקת קובץ על רשומות ההרשאות המקושרות (CASCADE).
"""

from pathlib import Path
import pytest
from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    create_engine,
    event,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from file_operations import (
    MAX_FILE_SIZE_BYTES,
    delete_file,
    download_file,
    move_file,
    rename_file,
    upload_file,
)
from folder_utils import normalize_folder_path


# --- הגדרת מודלים זמניים לבדיקה מבודדת של שכבת הקבצים והתיקיות ---


class Base(DeclarativeBase):
    """מחלקת הבסיס עבור מודלי SQLAlchemy בבדיקות."""
    pass


class User(Base):
    """מודל משתמש בסיסי לצורך קשרי בעלות והרשאות בבדיקה."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(100), unique=True, nullable=False)


class VaultFile(Base):
    """מודל קובץ בכספת השומר תוכן בינארי (BLOB) ונתיב תיקייה לוגי."""
    __tablename__ = "files"

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    original_name = Column(String(255), nullable=False)
    folder_path = Column(String(500), nullable=False, default="/")
    content = Column(LargeBinary, nullable=False)
    size_bytes = Column(Integer, nullable=False)


class FilePermission(Base):
    """מודל הרשאות אישיות לקובץ עבור משתמשים משותפים."""
    __tablename__ = "file_permissions"

    id = Column(Integer, primary_key=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    can_view = Column(Integer, default=0)
    can_download = Column(Integer, default=0)
    can_edit = Column(Integer, default=0)
    can_delete = Column(Integer, default=0)

    __table_args__ = (UniqueConstraint("file_id", "user_id"),)


# --- Fixtures להקמת מסד נתונים זמני בזיכרון עם אכיפת מפתחות זרים ---


@pytest.fixture()
def db_session():
    """יוצר מסד נתונים SQLite בזיכרון עם PRAGMA foreign_keys=ON ומשתמשי בדיקה."""
    engine = create_engine("sqlite:///:memory:", echo=False)

    @event.listens_for(engine, "connect")
    def enable_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()

    # יצירת 3 משתמשים לבדיקת בעלות, שיתוף וחסימת גישה
    owner = User(id=1, username="owner_user")
    shared = User(id=2, username="shared_user")
    unauthorized = User(id=3, username="no_perm_user")
    session.add_all([owner, shared, unauthorized])
    session.commit()

    yield session
    session.close()


# --- מקרי הבדיקה ---


def test_normalize_folder_path():
    """בודק נרמול נתיבי תיקיות לוגיים וחסימת נתיבים לא תקינים (..)."""
    assert normalize_folder_path(None) == "/"
    assert normalize_folder_path("") == "/"
    assert normalize_folder_path("/") == "/"
    assert normalize_folder_path("לימודים/פייתון") == "/לימודים/פייתון/"
    assert normalize_folder_path("/לימודים/פייתון/") == "/לימודים/פייתון/"

    with pytest.raises(ValueError):
        normalize_folder_path("/לימודים/../סודי/")


def test_upload_rejects_empty_and_oversized(db_session: Session, tmp_path: Path):
    """בודק דחיית קובץ ריק (0 בתים) וקובץ שחורג ממגבלת 5 MiB."""
    # קובץ ריק
    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")
    with pytest.raises(ValueError):
        upload_file(db_session, VaultFile, owner_id=1, source_path=empty_file)

    # קובץ גדול מ-5 MiB
    big_file = tmp_path / "big.bin"
    big_file.write_bytes(b"a" * (MAX_FILE_SIZE_BYTES + 1))
    with pytest.raises(ValueError):
        upload_file(db_session, VaultFile, owner_id=1, source_path=big_file)


def test_upload_download_rename_move_delete(db_session: Session, tmp_path: Path):
    """בודק מחזור CRUD מלא: העלאת BLOB, הורדה, שינוי שם, העברה לוגית ומחיקה."""
    src = tmp_path / "notes.txt"
    payload = b"hello file vault ×©×××"
    src.write_bytes(payload)

    # 1. העלאת קובץ ונרמול תיקיית היעד
    record = upload_file(
        db_session,
        VaultFile,
        owner_id=1,
        source_path=src,
        folder_path="לימודים/סייבר",
    )
    db_session.commit()

    assert record.id is not None
    assert record.folder_path == "/לימודים/סייבר/"
    assert record.size_bytes == len(payload)
    assert len(record.content) == record.size_bytes

    # 2. משתמש ללא הרשאה נחסם בעת ניסיון הורדה
    with pytest.raises(PermissionError):
        download_file(
            db_session,
            VaultFile,
            record.id,
            actor_user_id=3,
            file_permission_cls=FilePermission,
        )

    # 3. הבעלים מוריד את הקובץ ומאמת זהות בתים מלאה
    restored = tmp_path / "restored.bin"
    downloaded = download_file(
        db_session,
        VaultFile,
        record.id,
        actor_user_id=1,
        file_permission_cls=FilePermission,
        output_path=restored,
    )
    assert downloaded == payload
    assert restored.read_bytes() == payload

    # 4. שינוי שם הקובץ והעברתו לתיקייה לוגית אחרת
    rename_file(db_session, VaultFile, record.id, "notes_v2.txt")
    move_file(db_session, VaultFile, record.id, "/ארכיון/2026")
    db_session.commit()

    refreshed = db_session.get(VaultFile, record.id)
    assert refreshed.original_name == "notes_v2.txt"
    assert refreshed.folder_path == "/ארכיון/2026/"

    # 5. מחיקת הקובץ ווידוא הסרתו ממסד הנתונים
    assert delete_file(db_session, VaultFile, record.id) is True
    db_session.commit()
    assert db_session.get(VaultFile, record.id) is None


def test_delete_file_permissions_behavior(db_session: Session, tmp_path: Path):
    """בודק מחיקה מדורגת (CASCADE) של הרשאות FilePermission בעת מחיקת קובץ."""
    src = tmp_path / "shared_doc.txt"
    src.write_bytes(b"shared document content")

    record = upload_file(
        db_session,
        VaultFile,
        owner_id=1,
        source_path=src,
        folder_path="/משותף/",
    )
    perm = FilePermission(
        file_id=record.id,
        user_id=2,
        can_view=1,
        can_download=1,
        can_edit=0,
        can_delete=0,
    )
    db_session.add(perm)
    db_session.commit()

    # וידוא שההרשאה קיימת לפני המחיקה
    assert (
        db_session.execute(
            select(FilePermission).where(FilePermission.file_id == record.id)
        ).scalar_one_or_none()
        is not None
    )

    # מחיקת הקובץ ובדיקה שההרשאה נמחקה יחד איתו
    assert delete_file(db_session, VaultFile, record.id) is True
    db_session.commit()

    remaining_perm = db_session.execute(
        select(FilePermission).where(FilePermission.file_id == record.id)
    ).scalar_one_or_none()
    assert remaining_perm is None
