from models import VaultFile
from database import Base, SessionLocal, engine
from user_operations import create_user, set_user_active
from permission_operations import (
    can_delete,
    can_download,
    can_edit,
    can_view,
    grant_permission,
    revoke_permission,
)


def run_student3_tests() -> None:
    Base.metadata.create_all(engine)

    with SessionLocal() as session:
        # 1. יצירת משתמשים
        alice = create_user(session, "alice_test", "sha256$demo_hash_1")
        bob = create_user(session, "bob_test", "sha256$demo_hash_2")
        charlie = create_user(session, "charlie_test", "sha256$demo_hash_3")

        # 2. בדיקת שם משתמש כפול + rollback
        try:
            create_user(session, "alice_test", "sha256$other")
            assert False, "היה אמור להיכשל על שם משתמש כפול"
        except ValueError as err:
            print("עבר: מניעת שם משתמש כפול ->", err)

        # קובץ דמה בבעלות אליס לצורך בדיקת ההרשאות
        sample_file = VaultFile(
            owner_id=alice.id,
            original_name="secret.txt",
            folder_path="/",
            content=b"top secret",
            size_bytes=10,
        )
        session.add(sample_file)
        session.flush()

        # 3. הענקת הרשאות ע"י הבעלים
        grant_permission(
            session,
            actor_user_id=alice.id,
            file_id=sample_file.id,
            target_user_id=bob.id,
            can_view=True,
            can_download=True,
            can_edit=False,
            can_delete=False,
        )
        assert can_view(session, sample_file.id, bob.id) is True
        assert can_download(session, sample_file.id, bob.id) is True
        assert can_edit(session, sample_file.id, bob.id) is False
        assert can_delete(session, sample_file.id, bob.id) is False
        assert can_delete(session, sample_file.id, alice.id) is True
        assert can_view(session, sample_file.id, charlie.id) is False
        print("עבר: בדיקות בעלות והרשאות צפייה/הורדה/עריכה/מחיקה")

        # 4. בדיקת הרשאה כפולה + rollback
        try:
            grant_permission(session, alice.id, sample_file.id, bob.id)
            assert False, "היה אמור להיכשל על הרשאה כפולה"
        except ValueError as err:
            print("עבר: מניעת הרשאה כפולה ->", err)

        # 5. בדיקת ניסיון הענקת הרשאה ע"י מי שאינו הבעלים
        try:
            grant_permission(session, bob.id, sample_file.id, charlie.id)
            assert False, "היה אמור להיכשל כי בוב אינו הבעלים"
        except PermissionError as err:
            print("עבר: מניעת הענקת הרשאה ללא בעלות ->", err)

        # 6. בדיקת FK שאינו קיים (משתמש יעד לא קיים)
        try:
            grant_permission(session, alice.id, sample_file.id, target_user_id=999999)
            assert False, "היה אמור להיכשל על FK לא קיים"
        except ValueError as err:
            print("עבר: מניעת FK לא קיים ->", err)

        # 7. השבתת משתמש וביטול הרשאה
        set_user_active(session, bob.id, False)
        assert can_download(session, sample_file.id, bob.id) is False
        set_user_active(session, bob.id, True)
        assert revoke_permission(session, alice.id, sample_file.id, bob.id) is True
        assert can_view(session, sample_file.id, bob.id) is False
        print("עבר: השבתת משתמש וביטול הרשאה")

        session.rollback()  # מנקה את נתוני הבדיקה בסיום


if __name__ == "__main__":
    run_student3_tests()