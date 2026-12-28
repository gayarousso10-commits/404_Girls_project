from __future__ import annotations

import hashlib
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from file_repository import FileRepository
from file_service import FileService, FileServiceError, MAX_FILE_SIZE_BYTES
from folder_utils import normalize_folder_path
from models import Base, FilePermission, VaultFile

try:
    from models import User
except ImportError:  # pragma: no cover
    User = None  # type: ignore[assignment]


@pytest.fixture()
def session() -> Session:
    """יוצר בסיס נתונים SQLite בזיכרון עבור כל בדיקה בנפרד."""
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _create_user_if_needed(
    db: Session, user_id: int, username: str, is_active: bool = True
) -> int:
    if User is None:
        return user_id

    existing = db.get(User, user_id)
    if existing is not None:
        return int(existing.id)

    kwargs: dict[str, Any] = {"id": user_id}
    if hasattr(User, "username"):
        kwargs["username"] = username
    if hasattr(User, "password_hash"):
        kwargs["password_hash"] = "hashed_dummy"
    if hasattr(User, "is_active"):
        kwargs["is_active"] = is_active

    user = User(**kwargs)
    db.add(user)
    db.flush()
    return int(user.id)


def _grant_permission(
    db: Session,
    *,
    file_id: int,
    user_id: int,
    can_view: bool = False,
    can_download: bool = False,
    can_edit: bool = False,
    can_delete: bool = False,
) -> FilePermission:
    perm = FilePermission(
        file_id=file_id,
        user_id=user_id,
        can_view=can_view,
        can_download=can_download,
        can_edit=can_edit,
        can_delete=can_delete,
    )
    db.add(perm)
    db.flush()
    return perm


def test_upload_and_download_owner_roundtrip(session: Session) -> None:
    owner_id = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)

    payload = b"hello cybervault 3.2"
    file_id = service.upload_file(
        actor_user_id=owner_id,
        filename="report.txt",
        content=payload,
        folder_path="/docs",
        expected_size=len(payload),
        auto_commit=True,
    )

    assert isinstance(file_id, int) and file_id > 0

    downloaded = service.download_file(owner_id, file_id)
    assert downloaded["file_id"] == file_id
    assert downloaded["filename"] == "report.txt"
    assert downloaded["size_bytes"] == len(payload)
    assert downloaded["content"] == payload
    assert downloaded["sha256"] == hashlib.sha256(payload).hexdigest()


def test_upload_requires_authentication(session: Session) -> None:
    service = FileService(session)
    with pytest.raises(FileServiceError) as exc:
        service.upload_file(0, "a.txt", b"data")
    assert exc.value.code == "NOT_AUTHENTICATED"


@pytest.mark.parametrize(
    "bad_name",
    ["", "   ", ".", "..", "../secret.txt", "a/b.txt", r"a\b.txt", "a" * 256],
)
def test_upload_rejects_invalid_filenames(session: Session, bad_name: str) -> None:
    owner_id = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)
    with pytest.raises(FileServiceError) as exc:
        service.upload_file(owner_id, bad_name, b"data")
    assert exc.value.code == "INVALID_FILENAME"


def test_upload_rejects_empty_content(session: Session) -> None:
    owner_id = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)
    with pytest.raises(FileServiceError) as exc:
        service.upload_file(owner_id, "empty.txt", b"")
    assert exc.value.code == "INVALID_REQUEST"


def test_upload_rejects_file_larger_than_5mib(session: Session) -> None:
    owner_id = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)
    too_big = b"x" * (MAX_FILE_SIZE_BYTES + 1)
    with pytest.raises(FileServiceError) as exc:
        service.upload_file(owner_id, "big.bin", too_big)
    assert exc.value.code == "FILE_TOO_LARGE"


def test_upload_rejects_mismatched_expected_size(session: Session) -> None:
    owner_id = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)
    with pytest.raises(FileServiceError) as exc:
        service.upload_file(owner_id, "a.txt", b"1234", expected_size=10)
    assert exc.value.code == "INVALID_REQUEST"


def test_get_my_files_returns_only_owner_metadata_without_content(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    bob = _create_user_if_needed(session, 2, "bob")
    service = FileService(session)

    f1 = service.upload_file(alice, "alice1.txt", b"aaa", auto_commit=True)
    service.upload_file(bob, "bob1.txt", b"bbb", auto_commit=True)

    files = service.get_my_files(alice)
    assert len(files) == 1
    assert files[0]["file_id"] == f1
    assert files[0]["original_name"] == "alice1.txt"
    assert "content" not in files[0]


def test_download_denied_without_permission_and_allowed_with_view_and_download(
    session: Session,
) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    bob = _create_user_if_needed(session, 2, "bob")
    service = FileService(session)

    file_id = service.upload_file(alice, "shared.txt", b"secret-content", auto_commit=True)

    with pytest.raises(FileServiceError) as exc:
        service.download_file(bob, file_id)
    assert exc.value.code == "PERMISSION_DENIED"

    _grant_permission(session, file_id=file_id, user_id=bob, can_view=True, can_download=True)
    session.commit()
    result = service.download_file(bob, file_id)
    assert result["content"] == b"secret-content"


def test_rename_file_checks_edit_permission_and_preserves_content(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    bob = _create_user_if_needed(session, 2, "bob")
    service = FileService(session)

    file_id = service.upload_file(alice, "old.txt", b"unchanged", auto_commit=True)

    with pytest.raises(FileServiceError) as exc:
        service.rename_file(bob, file_id, "hacked.txt")
    assert exc.value.code == "PERMISSION_DENIED"

    _grant_permission(session, file_id=file_id, user_id=bob, can_view=True, can_edit=True)
    session.commit()
    updated = service.rename_file(bob, file_id, "new.txt", auto_commit=True)
    assert updated["file_id"] == file_id
    assert updated["original_name"] == "new.txt"
    assert updated["updated_at"] is not None

    record = session.get(VaultFile, file_id)
    assert record is not None
    assert record.content == b"unchanged"


def test_delete_file_removes_file_and_permissions_atomically(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    bob = _create_user_if_needed(session, 2, "bob")
    service = FileService(session)

    file_id = service.upload_file(alice, "to_delete.txt", b"bye", auto_commit=True)
    _grant_permission(session, file_id=file_id, user_id=bob, can_view=True, can_download=True)
    session.commit()

    with pytest.raises(FileServiceError) as exc:
        service.delete_file(bob, file_id)
    assert exc.value.code == "PERMISSION_DENIED"

    assert service.delete_file(alice, file_id, auto_commit=True) is True
    assert session.get(VaultFile, file_id) is None

    remaining_perms = session.scalars(
        select(FilePermission).where(FilePermission.file_id == file_id)
    ).all()
    assert remaining_perms == []


def test_file_not_found_errors(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)

    for action in (
        lambda: service.download_file(alice, 9999),
        lambda: service.rename_file(alice, 9999, "x.txt"),
        lambda: service.delete_file(alice, 9999),
        lambda: service.get_file_details(alice, 9999),
    ):
        with pytest.raises(FileServiceError) as exc:
            action()
        assert exc.value.code == "FILE_NOT_FOUND"


def test_custom_permission_checker_is_respected(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    calls: list[tuple[int, int, str]] = []

    def deny_all_checker(
        db: Session, actor_user_id: int, file_id: int, required_flag: str
    ) -> bool:
        calls.append((actor_user_id, file_id, required_flag))
        return False

    service = FileService(session, permission_checker=deny_all_checker)
    file_id = service.upload_file(alice, "doc.txt", b"data", auto_commit=True)

    with pytest.raises(FileServiceError) as exc:
        service.download_file(alice, file_id)
    assert exc.value.code == "PERMISSION_DENIED"
    assert calls == [(alice, file_id, "download")]


def test_move_file_repository_helper(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    repo = FileRepository(session)
    record = repo.create_file(
        owner_id=alice,
        original_name="move_me.txt",
        folder_path="/root",
        content=b"payload",
        size_bytes=7,
    )
    session.commit()

    moved = repo.move_file(int(record.id), "/archive")
    session.commit()
    assert moved is not None
    assert moved.folder_path == "/archive"
    assert moved.updated_at is not None


def test_search_and_sort_files_filters_and_orders(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    bob = _create_user_if_needed(session, 2, "bob")
    service = FileService(session)

    service.upload_file(alice, "report_small.txt", b"a", folder_path="/docs", auto_commit=True)
    service.upload_file(
        alice, "report_large.txt", b"a" * 10, folder_path="/docs", auto_commit=True
    )
    service.upload_file(alice, "notes.txt", b"a" * 5, folder_path="/other", auto_commit=True)
    service.upload_file(bob, "report_bob.txt", b"a" * 20, folder_path="/docs", auto_commit=True)

    results = service.search_and_sort_files(
        alice,
        query_text="report",
        folder_path="/docs",
        sort_by="size",
        sort_dir="desc",
    )
    assert [item["original_name"] for item in results] == [
        "report_large.txt",
        "report_small.txt",
    ]
    assert all("content" not in item for item in results)

    with pytest.raises(FileServiceError) as exc:
        service.search_and_sort_files(alice, sort_by="invalid_col")
    assert exc.value.code == "INVALID_REQUEST"


def test_get_file_details_owner_and_permission_enforcement(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    bob = _create_user_if_needed(session, 2, "bob")
    service = FileService(session)

    file_id = service.upload_file(
        alice, "secret.pdf", b"123456", folder_path="/work", auto_commit=True
    )

    details = service.get_file_details(alice, file_id)
    assert details["file_id"] == file_id
    assert details["original_name"] == "secret.pdf"
    assert details["folder_path"] == normalize_folder_path("/work")
    assert details["size_bytes"] == 6
    assert "content" not in details

    with pytest.raises(FileServiceError) as exc:
        service.get_file_details(bob, file_id)
    assert exc.value.code == "PERMISSION_DENIED"

    _grant_permission(session, file_id=file_id, user_id=bob, can_view=True)
    session.commit()
    assert service.get_file_details(bob, file_id)["file_id"] == file_id


def test_get_storage_stats_aggregates_by_folder(session: Session) -> None:
    alice = _create_user_if_needed(session, 1, "alice")
    service = FileService(session)

    service.upload_file(alice, "a.txt", b"123", folder_path="/docs", auto_commit=True)
    service.upload_file(alice, "b.txt", b"12345", folder_path="/docs", auto_commit=True)
    service.upload_file(alice, "c.txt", b"12", folder_path="/imgs", auto_commit=True)

    stats = service.get_storage_stats(alice)
    assert stats["owner_id"] == alice
    assert stats["total_files"] == 3
    assert stats["total_bytes"] == 10
    assert stats["by_folder"] == [
        {
            "folder_path": normalize_folder_path("/docs"),
            "file_count": 2,
            "total_bytes": 8,
        },
        {
            "folder_path": normalize_folder_path("/imgs"),
            "file_count": 1,
            "total_bytes": 2,
        },
    ]