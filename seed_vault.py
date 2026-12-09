from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from database import SessionLocal
from file_operations import list_files_in_folder, upload_file
from init_db import init_db
from permission_operations import grant_permission
from user_operations import create_user


def seed_vault(session: Session, temp_samples_dir: Path) -> None:
    """מאכלס 4 משתמשים, לפחות 6 קבצים קטנים ולפחות 5 הרשאות אישיות ללא כפילויות."""
    temp_samples_dir.mkdir(parents=True, exist_ok=True)

    # 1. יצירת 4 משתמשים עם גיבוי סיסמה תקין (ללא סיסמה גלויה)
    users_spec = [
        ("alice", "$2b$12$k8mN9pQ2rS5tV8wX1yZ3aO6bC9dE2fG5hJ8kL1mN4pQ7rS0tV3wX6"),
        ("bob", "$2b$12$m1nB4vC7xZ0lK3jH6gF9dS2aP5oI8uY1tR4eW7qA0zX3cV6bN9mL2"),
        ("charlie", "$2b$12$q2wE5rT8yU1iO4pA7sD0fG3hJ6kL9zX2cV5bN8mQ1wE4rT7yU0iO3"),
        ("diana", "$2b$12$z9xC6vB3nM0aS7dF4gH1jK8lP5oI2uY9tR6eW3qA0sD7fG4hJ1kL8"),
    ]

    users = [
        create_user(session, username=uname, password_hash=phash, is_active=True)
        for uname, phash in users_spec
    ]
    session.flush()
    alice, bob, charlie, diana = users

    # 2. יצירת ושמירת לפחות 6 קבצים קטנים והדפסת ה-ID שלהם
    files_spec = [
        ("readme.txt", b"Hello Vault - sample txt file\n", "/"),
        ("notes.txt", "הערות כספת וסייבר\n".encode("utf-8"), "/לימודים/"),
        ("python_guide.txt", b"Python folder path test\n", "/לימודים/פייתון/"),
        ("spec.pdf", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n", "/מסמכים/"),
        ("avatar.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "/תמונות/"),
        ("backup_info.txt", b"Small test file #6\n", "/ארכיון/"),
    ]

    uploaded_files = []
    for idx, (fname, raw_data, folder) in enumerate(files_spec):
        src = temp_samples_dir / fname
        src.write_bytes(raw_data)
        owner = users[idx % len(users)]
        record = upload_file(
            session=session,
            owner_id=owner.id,
            source_path=src,
            folder_path=folder,
        )
        session.flush()
        assert record.size_bytes == len(record.content)
        print(f"File '{record.original_name}' -> id={record.id}, size_bytes={record.size_bytes}")
        uploaded_files.append(record)

    # 3. הוספת 5 הרשאות אישיות ללא כפילויות (file_id, user_id)
    # שים לב: actor_user_id הוא בעל הקובץ ו-target_user_id הוא משתמש אחר
    perm_spec = [
        (uploaded_files[0].owner_id, uploaded_files[0].id, bob.id, True, True, False, False),
        (uploaded_files[0].owner_id, uploaded_files[0].id, charlie.id, True, False, False, False),
        (uploaded_files[1].owner_id, uploaded_files[1].id, diana.id, True, True, True, False),
        (uploaded_files[2].owner_id, uploaded_files[2].id, alice.id, True, True, False, False),
        (uploaded_files[3].owner_id, uploaded_files[3].id, bob.id, True, False, False, False),
    ]

    for actor_id, fid, target_id, v, d, e, dl in perm_spec:
        if actor_id == target_id:
            target_id = diana.id if actor_id != diana.id else charlie.id
        grant_permission(
            session=session,
            actor_user_id=actor_id,
            file_id=fid,
            target_user_id=target_id,
            can_view=v,
            can_download=d,
            can_edit=e,
            can_delete=dl,
        )

    session.commit()
    print("Done seeding: 4 users, 6 files, 5 permissions.")
    print("Files in /לימודים/פייתון/:", [f.original_name for f in list_files_in_folder(session, "/לימודים/פייתון/")])


if __name__ == "__main__":
    init_db()
    with SessionLocal() as db:
        seed_vault(db, Path("seed_samples"))