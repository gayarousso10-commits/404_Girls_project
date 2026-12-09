
from sqlalchemy import inspect, create_engine
from database import Base
from models import User, VaultFile, FilePermission
import pytest
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import event
from database import enable_fk
import init_db


def test_create_tables():
    """בדיקה שכל שלוש הטבלאות נוצרות בהצלחה."""

    test_engine = create_engine("sqlite:///:memory:")  # מסד נתונים זמני לבדיקה

    try:
        Base.metadata.create_all(test_engine)  # יצירת הטבלאות
        inspector = inspect(test_engine)  # בדיקת מבנה מסד הנתונים
        tables = inspector.get_table_names()  # קבלת שמות הטבלאות

        assert "users" in tables  # בדיקת טבלת המשתמשים
        assert "files" in tables  # בדיקת טבלת הקבצים
        assert "file_permissions" in tables  # בדיקת טבלת ההרשאות
        assert len(tables) == 3  # וידוא שנוצרו בדיוק שלוש טבלאות
    finally:
        test_engine.dispose()  # שחרור משאבי מסד הבדיקות


def test_foreign_key():
    """בדיקה שלא ניתן להוסיף קובץ עם בעלים שאינו קיים."""

    test_engine = create_engine("sqlite:///:memory:")  # מסד נתונים זמני
    event.listen(test_engine, "connect", enable_fk)  # הפעלת אכיפת מפתחות זרים

    try:
        Base.metadata.create_all(test_engine)  # יצירת הטבלאות

        with Session(test_engine) as session:

            invalid_file = VaultFile(
                owner_id=999,  # משתמש שאינו קיים
                original_name="test.txt",
                content=b"Hello",
                size_bytes=5
            )

            session.add(invalid_file)  # ניסיון להוסיף קובץ

            with pytest.raises(IntegrityError):
                session.commit()  # אמורה להתרחש שגיאת תקינות

            session.rollback()  # ביטול הפעולה שנכשלה

    finally:
        test_engine.dispose()  # שחרור משאבים


def test_duplicate_username():
    """בדיקה שלא ניתן ליצור שני משתמשים בעלי אותו שם."""

    test_engine = create_engine("sqlite:///:memory:")  # מסד נתונים זמני

    try:
        Base.metadata.create_all(test_engine)  # יצירת הטבלאות

        with Session(test_engine) as session:

            user1 = User(username="gaya", password_hash="test_hash1")
            session.add(user1)
            session.commit()  # שמירת המשתמש הראשון

            user2 = User(username="gaya", password_hash="test_hash2")
            session.add(user2)  # ניסיון להוסיף שם משתמש זהה

            with pytest.raises(IntegrityError):
                session.commit()  # ציפייה לשגיאת כפילות

            session.rollback()  # ביטול הפעולה שנכשלה
            assert session.query(User).count() == 1  # וידוא שנשאר משתמש אחד

    finally:
        test_engine.dispose()  # שחרור משאבים



def test_duplicate_permission():
    """בדיקה שלא ניתן ליצור הרשאה כפולה למשתמש ולקובץ."""

    test_engine = create_engine("sqlite:///:memory:")
    event.listen(test_engine, "connect", enable_fk)  # אכיפת מפתחות זרים

    try:
        Base.metadata.create_all(test_engine)

        with Session(test_engine) as session:

            owner = User(username="gaya", password_hash="test_hash1")
            receiver = User(username="shir", password_hash="test_hash2")

            session.add_all([owner, receiver])
            session.flush()  # קבלת מזהי המשתמשים

            file = VaultFile(
                owner_id=owner.id,
                original_name="test.txt",
                content=b"Hello",
                size_bytes=5
            )

            session.add(file)
            session.flush()  # קבלת מזהה הקובץ

            permission1 = FilePermission(
                file_id=file.id,
                user_id=receiver.id,
                can_view=True
            )

            session.add(permission1)
            session.commit()  # שמירת ההרשאה הראשונה

            permission2 = FilePermission(
                file_id=file.id,
                user_id=receiver.id,
                can_download=True
            )

            session.add(permission2)  # ניסיון ליצור הרשאה כפולה

            with pytest.raises(IntegrityError):
                session.commit()  # ציפייה לשגיאת כפילות

            session.rollback()  # ביטול הפעולה שנכשלה
            assert session.query(FilePermission).count() == 1  # וידוא שנשארה הרשאה אחת

    finally:
        test_engine.dispose()  # שחרור משאבים



def test_rollback():
    """בדיקה שניתן להמשיך לעבוד לאחר פעולה שנכשלה."""

    test_engine = create_engine("sqlite:///:memory:")  # מסד נתונים זמני

    try:
        Base.metadata.create_all(test_engine)  # יצירת הטבלאות

        with Session(test_engine) as session:

            user1 = User(username="gaya", password_hash="test_hash1")
            session.add(user1)
            session.commit()  # שמירת המשתמש הראשון

            duplicate = User(username="gaya", password_hash="test_hash2")
            session.add(duplicate)  # ניסיון להוסיף משתמש כפול

            with pytest.raises(IntegrityError):
                session.commit()  # ציפייה לשגיאה

            session.rollback()  # ביטול הטרנזקציה שנכשלה

            assert session.query(User).count() == 1  # המשתמש המקורי נשמר

            user2 = User(username="shir", password_hash="test_hash3")
            session.add(user2)
            session.commit()  # שמירת משתמש חדש לאחר השגיאה

            assert session.query(User).count() == 2  # וידוא שהמסד עדיין תקין

    finally:
        test_engine.dispose()  # שחרור משאבים


def test_reinitialize_database(monkeypatch):
    """בדיקה שאתחול חוזר אינו מוחק מידע קיים."""

    test_engine = create_engine("sqlite:///:memory:")  # מסד נתונים זמני
    monkeypatch.setattr(init_db, "engine", test_engine)  # החלפת המסד לצורך הבדיקה בלבד

    try:
        init_db.init_db()  # אתחול ראשון

        with Session(test_engine) as session:
            user = User(username="gaya", password_hash="test_hash")
            session.add(user)
            session.commit()  # שמירת המשתמש

            user_id = user.id  # שמירת מזהה המשתמש

        init_db.init_db()  # אתחול חוזר של מסד הנתונים

        with Session(test_engine) as session:
            saved_user = session.get(User, user_id)  # שליפת המשתמש

            assert saved_user is not None  # וידוא שהמשתמש לא נמחק
            assert saved_user.username == "gaya"  # וידוא שהמידע נשמר
            assert session.query(User).count() == 1  # וידוא מספר הרשומות

    finally:
        test_engine.dispose()  # שחרור משאבים


def test_delete_file_cascade():
    """בדיקה שמחיקת קובץ מוחקת גם את הרשאותיו."""

    test_engine = create_engine("sqlite:///:memory:")
    event.listen(test_engine, "connect", enable_fk)  # אכיפת מפתחות זרים

    try:
        Base.metadata.create_all(test_engine)

        with Session(test_engine) as session:
            owner = User(username="owner", password_hash="test_hash1")
            receiver = User(username="receiver", password_hash="test_hash2")

            session.add_all([owner, receiver])
            session.flush()  # קבלת מזהי המשתמשים

            file = VaultFile(
                owner_id=owner.id,
                original_name="test.txt",
                content=b"Hello",
                size_bytes=5
            )

            session.add(file)
            session.flush()  # קבלת מזהה הקובץ

            permission = FilePermission(
                file_id=file.id,
                user_id=receiver.id,
                can_view=True
            )

            session.add(permission)
            session.commit()

            assert session.query(FilePermission).count() == 1

            # מחיקה ישירה במסד לבדיקת ON DELETE CASCADE
            session.query(VaultFile).filter_by(id=file.id).delete()
            session.commit()

            assert session.query(VaultFile).count() == 0
            assert session.query(FilePermission).count() == 0
            assert session.query(User).count() == 2

    finally:
        test_engine.dispose()  # שחרור משאבים

