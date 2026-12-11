from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import SQLAlchemyError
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
from file_repository import FileRepository
from file_service import FileService, FileServiceError
from folder_utils import normalize_folder_path
from models import Base, FilePermission, VaultFile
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


# ---------------------------------------------------------------------------
# בדיקות פרויקט 3.1
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# בדיקות פרויקט 3.2 (FileRepository & FileService)
# ---------------------------------------------------------------------------


def test_3_2_upload_success_and_reject_invalid_inputs(db_session: Session) -> None:
    user = create_user(db_session, "alice_32", "hash_alice")
    db_session.flush()
    service = FileService(db_session)

    payload = b"Hello CyberVault 3.2"
    file_id = service.upload_file(
        actor_user_id=user.id,
        filename="notes.txt",
        content=payload,
        folder_path="לימודים/סייבר",
        expected_size=len(payload),
        auto_commit=True,
    )
    assert isinstance(file_id, int)
    saved = db_session.get(VaultFile, file_id)
    assert saved is not None
    assert saved.owner_id == user.id
    assert saved.original_name == "notes.txt"
    assert saved.folder_path == "/לימודים/סייבר/"
    assert saved.size_bytes == len(payload)
    assert saved.content == payload

    with pytest.raises(FileServiceError) as exc_empty:
        service.upload_file(actor_user_id=user.id, filename="empty.bin", content=b"")
    assert exc_empty.value.code == "INVALID_REQUEST"

    with pytest.raises(FileServiceError) as exc_big:
        service.upload_file(
            actor_user_id=user.id,
            filename="huge.bin",
            content=b"a" * (MAX_FILE_SIZE_BYTES + 1),
        )
    assert exc_big.value.code == "FILE_TOO_LARGE"

    with pytest.raises(FileServiceError) as exc_size:
        service.upload_file(
            actor_user_id=user.id,
            filename="mismatch.txt",
            content=b"12345",
            expected_size=99,
        )
    assert exc_size.value.code == "INVALID_REQUEST"

    with pytest.raises(FileServiceError) as exc_unauth:
        service.upload_file(actor_user_id=0, filename="anon.txt", content=b"abc")
    assert exc_unauth.value.code == "NOT_AUTHENTICATED"


def test_3_2_upload_rollback_prevents_partial_record(db_session: Session) -> None:
    user = create_user(db_session, "bob_32", "hash_bob")
    db_session.flush()
    service = FileService(db_session)

    with patch.object(service.repo, "create_file", side_effect=SQLAlchemyError("simulated disconnect")):
        with pytest.raises(FileServiceError) as exc_info:
            service.upload_file(
                actor_user_id=user.id,
                filename="partial.bin",
                content=b"partial-bytes",
            )
    assert exc_info.value.code == "DATABASE_ERROR"
    assert db_session.scalars(select(VaultFile)).all() == []


def test_3_2_get_my_files_returns_metadata_only_for_owner(db_session: Session) -> None:
    u1 = create_user(db_session, "owner1", "h1")
    u2 = create_user(db_session, "owner2", "h2")
    db_session.flush()
    service = FileService(db_session)

    f1_id = service.upload_file(
        actor_user_id=u1.id,
        filename="report.pdf",
        content=b"sensitive-blob-data",
        folder_path="/דוחות/",
        auto_commit=True,
    )
    service.upload_file(
        actor_user_id=u2.id,
        filename="other.txt",
        content=b"other-data",
        folder_path="/",
        auto_commit=True,
    )

    items = service.get_my_files(actor_user_id=u1.id)
    assert len(items) == 1
    assert items[0]["file_id"] == f1_id
    assert items[0]["original_name"] == "report.pdf"
    assert items[0]["folder_path"] == "/דוחות/"
    assert items[0]["size_bytes"] == len(b"sensitive-blob-data")
    assert "uploaded_at" in items[0]
    assert "content" not in items[0]


def test_3_2_download_sha256_and_permission_enforcement(db_session: Session, tmp_path: Path) -> None:
    owner = create_user(db_session, "dl_owner", "ho")
    allowed = create_user(db_session, "dl_allowed", "ha")
    denied = create_user(db_session, "dl_denied", "hd")
    db_session.flush()

    service = FileService(db_session)
    original_bytes = b"\x89PNG\r\n\x1a\nintegrity-check-payload\x00\xff"
    expected_sha = hashlib.sha256(original_bytes).hexdigest()

    file_id = service.upload_file(
        actor_user_id=owner.id,
        filename="image.png",
        content=original_bytes,
        auto_commit=True,
    )

    grant_permission(
        db_session,
        actor_user_id=owner.id,
        file_id=file_id,
        target_user_id=allowed.id,
        can_view=True,
        can_download=True,
    )
    db_session.commit()

    result = service.download_file(actor_user_id=allowed.id, file_id=file_id)
    assert result["filename"] == "image.png"
    assert result["size_bytes"] == len(original_bytes)
    assert result["content"] == original_bytes
    assert result["sha256"] == expected_sha
    assert FileService.compute_sha256(result["content"]) == expected_sha

    out_file = tmp_path / "downloaded.png"
    out_file.write_bytes(result["content"])
    assert out_file.read_bytes() == original_bytes

    with pytest.raises(FileServiceError) as exc_denied:
        service.download_file(actor_user_id=denied.id, file_id=file_id)
    assert exc_denied.value.code == "PERMISSION_DENIED"


def test_3_2_rename_and_delete_file_with_permissions_cleanup(db_session: Session) -> None:
    owner = create_user(db_session, "mod_owner", "hmo")
    viewer = create_user(db_session, "mod_viewer", "hmv")
    db_session.flush()

    service = FileService(db_session)
    orig_content = b"keep-me-unchanged"
    file_id = service.upload_file(
        actor_user_id=owner.id,
        filename="old_name.txt",
        content=orig_content,
        auto_commit=True,
    )

    grant_permission(
        db_session,
        actor_user_id=owner.id,
        file_id=file_id,
        target_user_id=viewer.id,
        can_view=True,
        can_download=False,
    )
    db_session.commit()

    with pytest.raises(FileServiceError) as exc_rename:
        service.rename_file(actor_user_id=viewer.id, file_id=file_id, new_name="hacked.txt")
    assert exc_rename.value.code == "PERMISSION_DENIED"

    renamed = service.rename_file(
        actor_user_id=owner.id,
        file_id=file_id,
        new_name="new_name.txt",
        auto_commit=True,
    )
    assert renamed["file_id"] == file_id
    assert renamed["original_name"] == "new_name.txt"
    record_after_rename = FileRepository(db_session).get_file_by_id(file_id)
    assert record_after_rename is not None
    assert record_after_rename.id == file_id
    assert record_after_rename.content == orig_content

    assert service.delete_file(actor_user_id=owner.id, file_id=file_id, auto_commit=True) is True
    assert FileRepository(db_session).get_file_by_id(file_id) is None
    leftover_perms = db_session.scalars(
        select(FilePermission).where(FilePermission.file_id == file_id)
    ).all()
    assert leftover_perms == []