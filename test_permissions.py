import hashlib
import pytest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from database import Base, enable_fk
from models import User, VaultFile
from permission_service import (
    PermissionService,
    PermissionServiceError,
    permission_checker
)
from file_service import FileService, FileServiceError
import json
from sqlalchemy.orm import sessionmaker
from session_manager import SessionManager
from permission_router import PermissionRequestRouter


# יצירת בסיס נתונים זמני ונפרד לבדיקות
@pytest.fixture
def setup_permissions():
    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", enable_fk)

    Base.metadata.create_all(engine)

    with Session(engine) as session:

        owner = User(
            username="alice",
            password_hash="test_hash"
        )

        guest = User(
            username="bob",
            password_hash="test_hash"
        )

        session.add_all([owner, guest])
        session.flush()

        sample_file = VaultFile(
            owner_id=owner.id,
            original_name="sample.txt",
            folder_path="/",
            content=b"Hello CyberVault",
            size_bytes=len(b"Hello CyberVault")
        )

        session.add(sample_file)
        session.flush()

        owner_id = owner.id
        guest_id = guest.id
        file_id = sample_file.id

        # שמירת נתוני ההכנה לפני בדיקת הפעולות
        session.commit()

        service = PermissionService(session)

        yield session, service, owner_id, guest_id, file_id

    engine.dispose()


# בדיקה 1 - לבעל הקובץ יש הרשאות מלאות
def test_owner_permissions(setup_permissions):
    _, service, owner_id, _, file_id = setup_permissions

    for action in ["view", "download", "edit", "delete"]:
        assert service.has_permission(
            owner_id, file_id, action
        ) is True


# בדיקה 2 - משתמש ללא הרשאה אינו יכול לבצע פעולות
def test_unauthorized_user(setup_permissions):
    _, service, _, guest_id, file_id = setup_permissions

    for action in ["view", "download", "edit", "delete"]:
        assert service.has_permission(
            guest_id, file_id, action
        ) is False


# בדיקה 3 - שיתוף קובץ והצגת הרשאות
def test_share_file(setup_permissions):
    _, service, owner_id, guest_id, file_id = setup_permissions

    service.share_file(
        owner_id,
        file_id,
        "bob",
        {"can_view": True, "can_download": True},
        auto_commit=True
    )

    assert service.has_permission(
        guest_id, file_id, "download"
    ) is True

    assert service.has_permission(
        guest_id, file_id, "delete"
    ) is False

    permissions = service.get_file_permissions(
        owner_id, file_id
    )

    assert len(permissions) == 1
    assert permissions[0]["username"] == "bob"
    assert permissions[0]["can_download"] is True


# בדיקה 4 - מניעת הרשאה כפולה
def test_duplicate_permission(setup_permissions):
    _, service, owner_id, _, file_id = setup_permissions

    service.share_file(
        owner_id,
        file_id,
        "bob",
        {"can_view": True},
        auto_commit=True
    )

    with pytest.raises(PermissionServiceError):
        service.share_file(
            owner_id,
            file_id,
            "bob",
            {"can_view": True}
        )

    assert len(
        service.get_file_permissions(owner_id, file_id)
    ) == 1


# בדיקה 5 - משתמש שאינו הבעלים לא יכול לשתף
def test_non_owner_cannot_share(setup_permissions):
    _, service, _, guest_id, file_id = setup_permissions

    with pytest.raises(PermissionServiceError) as exc:
        service.share_file(
            guest_id,
            file_id,
            "alice",
            {"can_view": True}
        )

    assert exc.value.code == "PERMISSION_DENIED"


# בדיקה 6 - הצגת הרשאות לבעלים בלבד
def test_non_owner_cannot_list_permissions(setup_permissions):
    _, service, _, guest_id, file_id = setup_permissions

    with pytest.raises(PermissionServiceError) as exc:
        service.get_file_permissions(guest_id, file_id)

    assert exc.value.code == "PERMISSION_DENIED"


# בדיקה 7 - ביטול הרשאה
def test_revoke_permission(setup_permissions):
    _, service, owner_id, guest_id, file_id = setup_permissions

    service.share_file(
        owner_id,
        file_id,
        "bob",
        {"can_view": True, "can_download": True},
        auto_commit=True
    )

    assert service.revoke_permission(
        owner_id, file_id, "bob", auto_commit=True
    ) is True

    assert service.has_permission(
        guest_id, file_id, "download"
    ) is False


# בדיקה 8 - הצגת קבצים משותפים ללא BLOB
def test_shared_files(setup_permissions):
    _, service, owner_id, guest_id, file_id = setup_permissions

    service.share_file(
        owner_id,
        file_id,
        "bob",
        {"can_view": True},
        auto_commit=True
    )

    files = service.list_shared_files(guest_id)

    assert len(files) == 1
    assert files[0]["file_id"] == file_id
    assert files[0]["owner_username"] == "alice"
    assert "content" not in files[0]


# בדיקה 9 - לא ניתן להעניק הורדה ללא צפייה
def test_download_requires_view(setup_permissions):
    _, service, owner_id, _, file_id = setup_permissions

    with pytest.raises(PermissionServiceError):
        service.share_file(
            owner_id,
            file_id,
            "bob",
            {"can_download": True}
        )


# בדיקה 10 - אינטגרציה עם FileService של תלמידה 2
def test_file_service_integration(setup_permissions):
    session, service, owner_id, guest_id, file_id = (
        setup_permissions
    )

    file_service = FileService(
        session,
        permission_checker=permission_checker
    )

    # ניסיון הורדה ללא הרשאה
    with pytest.raises(FileServiceError):
        file_service.download_file(guest_id, file_id)

    # הענקת הרשאת הורדה
    service.share_file(
        owner_id,
        file_id,
        "bob",
        {"can_view": True, "can_download": True},
        auto_commit=True
    )

    result = file_service.download_file(guest_id, file_id)

    # אימות שלמות הקובץ
    assert hashlib.sha256(result["content"]).digest() == (
        hashlib.sha256(b"Hello CyberVault").digest()
    )

    # ביטול ההרשאה
    service.revoke_permission(
        owner_id, file_id, "bob", auto_commit=True
    )

    # ניסיון הורדה נוסף חייב להידחות
    with pytest.raises(FileServiceError):
        file_service.download_file(guest_id, file_id)

# בדיקה 11 - משתמש לא פעיל אינו מורשה לפעול
def test_inactive_user(setup_permissions):
    session, service, owner_id, _, file_id = setup_permissions

    owner = session.get(User, owner_id)
    owner.is_active = False
    session.commit()

    assert service.has_permission(
        owner_id, file_id, "download"
    ) is False


# בדיקה 12 - רק הבעלים יכול לבטל הרשאה
def test_non_owner_cannot_revoke(setup_permissions):
    _, service, owner_id, guest_id, file_id = setup_permissions

    service.share_file(
        owner_id,
        file_id,
        "bob",
        {"can_view": True},
        auto_commit=True
    )

    with pytest.raises(PermissionServiceError) as exc:
        service.revoke_permission(
            guest_id, file_id, "bob"
        )

    assert exc.value.code == "PERMISSION_DENIED"

    assert service.has_permission(
        guest_id, file_id, "view"
    ) is True


# בדיקה 13 - ניסיון לשתף עם משתמש שאינו קיים
def test_share_with_missing_user(setup_permissions):
    _, service, owner_id, _, file_id = setup_permissions

    with pytest.raises(PermissionServiceError) as exc:
        service.share_file(
            owner_id,
            file_id,
            "missing_user",
            {"can_view": True}
        )

    assert exc.value.code == "USER_NOT_FOUND"


# בדיקה 14 - ניסיון גישה לקובץ שאינו קיים
def test_missing_file(setup_permissions):
    _, service, owner_id, _, _ = setup_permissions

    assert service.has_permission(
        owner_id, 999999, "download"
    ) is False

    with pytest.raises(PermissionServiceError) as exc:
        service.get_file_permissions(
            owner_id, 999999
        )

    assert exc.value.code == "FILE_NOT_FOUND"


# בדיקה 15 - משתמש ללא התחברות אינו יכול להציג קבצים
def test_unauthenticated_user(setup_permissions):
    _, service, _, _, _ = setup_permissions

    with pytest.raises(PermissionServiceError) as exc:
        service.list_shared_files(None)

    assert exc.value.code == "NOT_AUTHENTICATED"

# יצירת מנתב ומצבי התחברות נפרדים לצורך הבדיקות
@pytest.fixture
def setup_router(setup_permissions):
    session, service, owner_id, guest_id, file_id = setup_permissions

    manager = SessionManager()

    owner_session = manager.create_session()
    guest_session = manager.create_session()

    manager.authenticate(owner_session, owner_id, "alice")
    manager.authenticate(guest_session, guest_id, "bob")

    router = PermissionRequestRouter(
        manager,
        sessionmaker(bind=session.get_bind())
    )

    return router, manager, owner_session, guest_session, file_id


# בדיקה 16 - חסימת בקשה לאחר התנתקות
def test_router_logout(setup_router):
    router, manager, owner_session, _, file_id = setup_router

    manager.logout(owner_session)

    result = router.handle(
        "GET_FILE_PERMISSIONS",
        {"file_id": file_id},
        owner_session
    )

    assert result["status"] == "error"
    assert result["error_code"] == "NOT_AUTHENTICATED"


# בדיקה 17 - תהליך שיתוף וביטול הרשאה מלא
def test_router_share_and_revoke(setup_router):
    router, _, owner_session, guest_session, file_id = setup_router

    result = router.handle(
        "SHARE_FILE",
        {
            "file_id": file_id,
            "target_username": "bob",
            "permissions": {
                "can_view": True,
                "can_download": True
            }
        },
        owner_session
    )

    assert result["status"] == "success"

    shared_files = router.handle(
        "LIST_SHARED_FILES", {}, guest_session
    )

    assert shared_files["status"] == "success"
    assert len(shared_files["data"]["files"]) == 1

    # וידוא שהתשובה ניתנת להמרה ל-JSON
    assert isinstance(json.dumps(shared_files), str)

    permissions = router.handle(
        "GET_FILE_PERMISSIONS",
        {"file_id": file_id},
        owner_session
    )

    assert permissions["data"]["permissions"][0]["username"] == "bob"

    result = router.handle(
        "REVOKE_PERMISSION",
        {"file_id": file_id, "target_username": "bob"},
        owner_session
    )

    assert result["data"]["revoked"] is True

    shared_files = router.handle(
        "LIST_SHARED_FILES", {}, guest_session
    )

    assert shared_files["data"]["files"] == []


# בדיקה 18 - מניעת התחזות למשתמש אחר
def test_router_fake_identity(setup_router):
    router, manager, owner_session, guest_session, file_id = setup_router

    owner_id = manager.get_authenticated_user_id(owner_session)

    result = router.handle(
        "GET_FILE_PERMISSIONS",
        {
            "file_id": file_id,
            "actor_user_id": owner_id
        },
        guest_session
    )

    assert result["status"] == "error"
    assert result["error_code"] == "INVALID_REQUEST"


# בדיקה 19 - הפרדת הרשאות בין משתמשים מחוברים
def test_router_separate_users(setup_router):
    router, _, owner_session, guest_session, file_id = setup_router

    owner_result = router.handle(
        "GET_FILE_PERMISSIONS",
        {"file_id": file_id},
        owner_session
    )

    guest_result = router.handle(
        "GET_FILE_PERMISSIONS",
        {"file_id": file_id},
        guest_session
    )

    assert owner_result["status"] == "success"
    assert guest_result["error_code"] == "PERMISSION_DENIED"


# בדיקה 20 - טיפול בנתוני בקשה לא תקינים
def test_router_invalid_json(setup_router):
    router, _, owner_session, _, _ = setup_router

    result = router.handle(
        "SHARE_FILE", "{invalid", owner_session
    )

    assert result["status"] == "error"
    assert result["error_code"] == "INVALID_REQUEST"