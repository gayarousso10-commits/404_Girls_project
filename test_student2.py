from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from database import enable_fk
from file_operations import (
    MAX_FILE_SIZE_BYTES,
    delete_file,
    download_file,
    list_files_in_folder,
    move_file,
    rename_file,
    upload_file,
)
from folder_utils import normalize_folder_path
from models import Base, FilePermission
from permission_operations import grant_permission
from user_operations import create_user


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", enable_fk)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def test_task3_upload_id_and_size(db_session: Session, tmp_path: Path) -> None:
    user = create_user(db_session, "alice", "hash_alice")
    db_session.flush()

    sample = tmp_path / "doc.txt"
    payload = b"Sample vault content"
    sample.write_bytes(payload)

    record = upload_file(db_session, owner_id=user.id, source_path=sample, folder_path="/לימודים/")
    db_session.flush()

    assert record.id is not None
    assert record.size_bytes == len(record.content) == len(payload)
    assert record.folder_path == "/לימודים/"


def test_task5_download_wb_rename_move_and_delete_cascade(db_session: Session, tmp_path: Path) -> None:
    owner = create_user(db_session, "owner_user", "hash_owner")
    allowed_user = create_user(db_session, "allowed_user", "hash_allowed")
    db_session.flush()

    src = tmp_path / "original.bin"
    original_bytes = b"\x00\x01\x02binary-data-test\xff"
    src.write_bytes(original_bytes)

    file_rec = upload_file(db_session, owner_id=owner.id, source_path=src, folder_path="/")
    db_session.flush()

    grant_permission(
        db_session,
        actor_user_id=owner.id,
        file_id=file_rec.id,
        target_user_id=allowed_user.id,
        can_view=True,
        can_download=True,
    )
    db_session.commit()

    # הורדה וכתיבה לדיסק ב-'wb' + בדיקת זהות בתים
    restored_path = tmp_path / "restored.bin"
    downloaded = download_file(db_session, file_id=file_rec.id, actor_user_id=allowed_user.id)
    with open(restored_path, "wb") as f_out:
        f_out.write(downloaded)

    assert restored_path.read_bytes() == original_bytes

    # שינוי original_name והעברת folder_path בלבד
    rename_file(db_session, file_id=file_rec.id, new_name="renamed.bin")
    move_file(db_session, file_id=file_rec.id, new_folder_path="/לימודים/פייתון/")
    db_session.commit()

    assert file_rec.original_name == "renamed.bin"
    assert file_rec.folder_path == "/לימודים/פייתון/"

    # מחיקת קובץ ובדיקה שהרשאותיו נמחקו
    assert delete_file(db_session, file_id=file_rec.id, auto_commit=True) is True
    remaining_perms = db_session.scalars(
        select(FilePermission).where(FilePermission.file_id == file_rec.id)
    ).all()
    assert remaining_perms == []


def test_task6_normalize_and_list_by_folder(db_session: Session, tmp_path: Path) -> None:
    user = create_user(db_session, "student", "hash_student")
    db_session.flush()

    assert normalize_folder_path("לימודים/פייתון") == "/לימודים/פייתון/"
    assert normalize_folder_path("/") == "/"

    f1 = tmp_path / "a.txt"
    f2 = tmp_path / "b.txt"
    f1.write_bytes(b"A")
    f2.write_bytes(b"B")

    upload_file(db_session, owner_id=user.id, source_path=f1, folder_path="לימודים/פייתון")
    upload_file(db_session, owner_id=user.id, source_path=f2, folder_path="/אחר/")
    db_session.commit()

    in_python = list_files_in_folder(db_session, "/לימודים/פייתון/")
    assert [x.original_name for x in in_python] == ["a.txt"]


def test_task7_zero_size_over_5mib_and_unauthorized_download(db_session: Session, tmp_path: Path) -> None:
    owner = create_user(db_session, "u1", "h1")
    outsider = create_user(db_session, "u2", "h2")
    db_session.flush()

    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")
    with pytest.raises(ValueError):
        upload_file(db_session, owner_id=owner.id, source_path=empty_file)

    big_file = tmp_path / "too_big.bin"
    big_file.write_bytes(b"x" * (MAX_FILE_SIZE_BYTES + 1))
    with pytest.raises(ValueError):
        upload_file(db_session, owner_id=owner.id, source_path=big_file)

    valid_file = tmp_path / "secret.txt"
    valid_file.write_bytes(b"secret")
    rec = upload_file(db_session, owner_id=owner.id, source_path=valid_file)
    db_session.commit()

    with pytest.raises(PermissionError):
        download_file(db_session, file_id=rec.id, actor_user_id=outsider.id)


def test_task7_pragma_fk_on_and_non_owner_cannot_grant_permission(
    db_session: Session, tmp_path: Path
) -> None:
    fk_status = db_session.execute(text("PRAGMA foreign_keys")).scalar_one()
    assert fk_status == 1

    owner = create_user(db_session, "owner_grant", "hash_og")
    non_owner = create_user(db_session, "non_owner_grant", "hash_nog")
    target = create_user(db_session, "target_grant", "hash_tg")
    db_session.flush()

    f = tmp_path / "private.txt"
    f.write_bytes(b"private data")
    rec = upload_file(db_session, owner_id=owner.id, source_path=f)
    db_session.commit()

    with pytest.raises(PermissionError):
        grant_permission(
            db_session,
            actor_user_id=non_owner.id,
            file_id=rec.id,
            target_user_id=target.id,
            can_view=True,
            can_download=True,
        )