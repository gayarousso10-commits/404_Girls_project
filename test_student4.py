import hashlib
from pathlib import Path
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database import SessionLocal
from init_db import init_db
from models import User, VaultFile
from seed_vault import seed_vault
from user_operations import get_user_by_username, set_user_active
from queries import (
    get_active_users,
    get_files_by_owner,
    get_files_in_folder,
    get_users_with_download_permission,
    get_viewable_files_for_user,
    count_files_per_owner,
)
from performance import run_performance_test


@pytest.fixture
def db_session():
    init_db()
    with SessionLocal() as session:
        if session.scalar(select(User.id)) is None:
            seed_vault(session, Path("seed_samples"))
        yield session
        session.rollback()


def test_get_active_users(db_session):
    active_before = get_active_users(db_session)
    assert len(active_before) > 0

    diana = get_user_by_username(db_session, "diana")
    set_user_active(db_session, diana.id, is_active=False, auto_commit=True)
    active_after = get_active_users(db_session)
    assert all(u.username != "diana" for u in active_after)

    # החזרת המצב לקדמותו
    set_user_active(db_session, diana.id, is_active=True, auto_commit=True)


def test_get_files_by_owner(db_session):
    alice = get_user_by_username(db_session, "alice")
    files = get_files_by_owner(db_session, alice.id)
    assert len(files) > 0
    # מוודא שחוזרות בדיוק 2 עמודות (שם וגודל) ללא ה-BLOB
    assert len(files[0]) == 2


def test_get_files_in_folder(db_session):
    files = get_files_in_folder(db_session, "/לימודים/פייתון/")
    assert isinstance(files, list)
    # בדיקת נרמול נתיב (ללא לוכסן בהתחלה ובסוף)
    files_unnormalized = get_files_in_folder(db_session, "לימודים/פייתון")
    assert files == files_unnormalized


def test_get_users_with_download_permission(db_session):
    first_file = db_session.scalar(select(VaultFile).order_by(VaultFile.id))
    users = get_users_with_download_permission(db_session, first_file.id)
    user_ids = {u.id for u in users}
    assert first_file.owner_id in user_ids


def test_get_viewable_files_for_user(db_session):
    bob = get_user_by_username(db_session, "bob")
    viewable = get_viewable_files_for_user(db_session, bob.id)
    assert len(viewable) > 0


def test_count_files_per_owner(db_session):
    counts = count_files_per_owner(db_session)
    all_users = db_session.scalars(select(User)).all()
    assert len(counts) == len(all_users)


def test_performance_and_sha256_integrity(db_session):
    alice = get_user_by_username(db_session, "alice")
    report = run_performance_test(db_session, owner_id=alice.id)
    assert report["sha256_match"] is True
    assert report["save_time_sec"] >= 0
    assert report["fetch_time_sec"] >= 0


