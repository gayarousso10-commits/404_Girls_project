import sys
from pathlib import Path
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# הוספת תיקיית השורש ותיקיות משנה (אם קיימות) לנתיב החיפוש של Python
ROOT_DIR = Path(__file__).resolve().parent
for candidate in [ROOT_DIR, ROOT_DIR / "server", ROOT_DIR / "repositories", ROOT_DIR / "services"]:
    if candidate.exists() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from database import Base
import models  # noqa: F401  # מבטיח שטבלת User תירשם ב-Base.metadata

# ייבוא גמיש שיעבוד בין אם הקבצים נמצאים בשורש הפרויקט ובין אם בתיקיות משנה
try:
    from user_repository import UserRepository
except ImportError:
    from repositories.user_repository import UserRepository

try:
    from auth_service import AuthService, AuthError
except ImportError:
    from services.auth_service import AuthService, AuthError

try:
    from session_manager import SessionManager, SessionState
except ImportError:
    from server.session_manager import SessionManager, SessionState


@pytest.fixture
def session_factory():
    """יוצר בסיס נתונים SQLite בזיכרון וטבלאות נקיות לכל בדיקה."""
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def auth_service(session_factory):
    return AuthService(session_factory=session_factory, user_repo_cls=UserRepository)


@pytest.fixture
def session_manager():
    return SessionManager()


def test_01_register_success_and_password_is_hashed(auth_service, session_factory):
    """בדיקה 01: רישום משתמש חדש נשמר עם גיבוב סיסמה (ולא סיסמה גלויה)."""
    result = auth_service.register("daniel", "SecretPass123")
    assert result["username"] == "daniel"
    assert isinstance(result["user_id"], int)

    db = session_factory()
    try:
        repo = UserRepository(db)
        user = repo.get_by_username("daniel")
        assert user is not None
        assert user.password_hash != "SecretPass123"
        assert len(user.password_hash) > 20
    finally:
        db.close()


def test_02_register_duplicate_username_rejected(auth_service):
    """בדיקה 02: רישום כפול עם אותו שם משתמש נדחה ללא קריסה."""
    auth_service.register("daniel", "SecretPass123")

    with pytest.raises(AuthError) as exc_info:
        auth_service.register("daniel", "AnotherPass456")

    assert exc_info.value.error_code == "USERNAME_EXISTS"


def test_03_login_success(auth_service):
    """בדיקה 03: התחברות עם שם משתמש וסיסמה נכונים מצליחה."""
    auth_service.register("noa", "MyStrongPass1")

    logged_in = auth_service.login("noa", "MyStrongPass1")
    assert logged_in["username"] == "noa"
    assert isinstance(logged_in["user_id"], int)


def test_04_login_wrong_password_or_inactive_user_rejected(auth_service, session_factory):
    """בדיקה 04: סיסמה שגויה, משתמש לא קיים או משתמש לא פעיל נדחים בהודעה כללית."""
    auth_service.register("noa", "MyStrongPass1")

    # סיסמה שגויה
    with pytest.raises(AuthError) as wrong_pw_exc:
        auth_service.login("noa", "WrongPassword")
    assert wrong_pw_exc.value.error_code == "INVALID_CREDENTIALS"

    # משתמש שלא קיים
    with pytest.raises(AuthError) as missing_exc:
        auth_service.login("ghost_user", "AnyPass123")
    assert missing_exc.value.error_code == "INVALID_CREDENTIALS"

    # משתמש לא פעיל (is_active=False)
    created = auth_service.register("inactive_user", "Pass12345")
    db = session_factory()
    try:
        repo = UserRepository(db)
        user = repo.get_by_id(created["user_id"])
        user.is_active = False
        db.commit()
    finally:
        db.close()

    with pytest.raises(AuthError) as inactive_exc:
        auth_service.login("inactive_user", "Pass12345")
    assert inactive_exc.value.error_code == "INVALID_CREDENTIALS"


def test_13_logout_blocks_protected_access(auth_service, session_manager):
    """בדיקה 13: לאחר Logout הסשן חוזר ל-NOT_AUTHENTICATED ומזהה המשתמש נמחק."""
    auth_service.register("daniel", "SecretPass123")
    login_data = auth_service.login("daniel", "SecretPass123")

    sid = session_manager.create_session()
    session_manager.authenticate(sid, login_data["user_id"], login_data["username"])
    assert session_manager.is_authenticated(sid) is True

    session_manager.logout(sid)
    assert session_manager.get_session(sid).state == SessionState.NOT_AUTHENTICATED
    assert session_manager.is_authenticated(sid) is False
    assert session_manager.get_authenticated_user_id(sid) is None


def test_14_two_clients_concurrent_no_identity_mixup(auth_service, session_manager):
    """בדיקה 14: שני לקוחות מחוברים במקביל נשמרים בסשנים נפרדים ללא ערבוב זהויות."""
    u1 = auth_service.register("user1", "PassUserOne1")
    u2 = auth_service.register("user2", "PassUserTwo2")

    s1 = session_manager.create_session()
    s2 = session_manager.create_session()

    assert session_manager.get_authenticated_user_id(s1) is None
    assert session_manager.get_authenticated_user_id(s2) is None

    auth1 = auth_service.login("user1", "PassUserOne1")
    auth2 = auth_service.login("user2", "PassUserTwo2")

    session_manager.authenticate(s1, auth1["user_id"], auth1["username"])
    session_manager.authenticate(s2, auth2["user_id"], auth2["username"])

    assert session_manager.get_authenticated_user_id(s1) == u1["user_id"]
    assert session_manager.get_authenticated_user_id(s2) == u2["user_id"]
    assert session_manager.get_authenticated_user_id(s1) != session_manager.get_authenticated_user_id(s2)