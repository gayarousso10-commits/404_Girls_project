import logging
from typing import Callable, Optional
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

# מומלץ להתקין: pip install bcrypt (או pwdlib / argon2-cffi)
import bcrypt

logger = logging.getLogger(__name__)


class AuthError(Exception):
    """שגיאת לוגיקת אימות עסקית עם קוד שגיאה מובנה."""

    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code
        self.message = message


class AuthService:
    """שירות ניהול משתמשים ואימות זהות (ללא שמירת סיסמאות גלויות או בלוגים)."""

    MIN_PASSWORD_LENGTH = 6
    MAX_USERNAME_LENGTH = 50

    def __init__(self, session_factory: Callable[[], Session], user_repo_cls):
        """
        :param session_factory: פונקציה שמחזירה SQLAlchemy Session חדש לכל פעולה
        :param user_repo_cls: מחלקת UserRepository המקבלת session ב-__init__
        """
        self._session_factory = session_factory
        self._user_repo_cls = user_repo_cls

    @staticmethod
    def _hash_password(plain_password: str) -> str:
        """מגבב סיסמה באמצעות bcrypt ומחזיר מחרוזת UTF-8."""
        password_bytes = plain_password.encode("utf-8")
        hashed = bcrypt.hashpw(password_bytes, bcrypt.gensalt())
        return hashed.decode("utf-8")

    @staticmethod
    def _verify_password(plain_password: str, password_hash: str) -> bool:
        """מאמת סיסמה מול גיבוב קיים."""
        if not plain_password or not password_hash:
            return False
        try:
            return bcrypt.checkpw(
                plain_password.encode("utf-8"),
                password_hash.encode("utf-8"),
            )
        except ValueError:
            return False

    @classmethod
    def _validate_credentials_input(cls, username: str, password: str) -> tuple[str, str]:
        """בודק תקינות בסיסית של שם משתמש וסיסמה."""
        if not isinstance(username, str) or not isinstance(password, str):
            raise AuthError("INVALID_REQUEST", "Invalid username or password format")

        clean_username = username.strip()
        if not clean_username or len(clean_username) > cls.MAX_USERNAME_LENGTH:
            raise AuthError("INVALID_REQUEST", "Invalid username")

        if any(ch.isspace() for ch in clean_username):
            raise AuthError("INVALID_REQUEST", "Username cannot contain whitespace")

        if len(password) < cls.MIN_PASSWORD_LENGTH:
            raise AuthError("INVALID_REQUEST", "Password does not meet minimum length")

        return clean_username, password

    def register(self, username: str, password: str) -> dict:
        """
        רושם משתמש חדש ושומר גיבוב סיסמה בלבד.
        במקרה כישלון מבצע rollback וסוגר את ה-Session.
        """
        clean_username, clean_password = self._validate_credentials_input(username, password)
        password_hash = self._hash_password(clean_password)

        session: Session = self._session_factory()
        try:
            user_repo = self._user_repo_cls(session)

            existing_user = user_repo.get_by_username(clean_username)
            if existing_user is not None:
                raise AuthError("USERNAME_EXISTS", "Username already exists")

            created_user = user_repo.create_user(
                username=clean_username,
                password_hash=password_hash,
                is_active=True,
            )
            session.commit()

            return {
                "user_id": created_user.id,
                "username": created_user.username,
            }

        except AuthError:
            session.rollback()
            raise
        except IntegrityError:
            session.rollback()
            raise AuthError("USERNAME_EXISTS", "Username already exists")
        except SQLAlchemyError:
            session.rollback()
            logger.exception("Database error during user registration")
            raise AuthError("DATABASE_ERROR", "Failed to register user")
        finally:
            session.close()

    def login(self, username: str, password: str) -> dict:
        """
        מאמת זהות משתמש ובודק שהחשבון פעיל.
        בכישלון מחזיר הודעה כללית שאינה חושפת אם המשתמש קיים.
        """
        if not isinstance(username, str) or not isinstance(password, str):
            raise AuthError("INVALID_CREDENTIALS", "Invalid username or password")

        clean_username = username.strip()
        if not clean_username or not password:
            raise AuthError("INVALID_CREDENTIALS", "Invalid username or password")

        session: Session = self._session_factory()
        try:
            user_repo = self._user_repo_cls(session)
            user = user_repo.get_by_username(clean_username)

            if user is None or not getattr(user, "is_active", False):
                raise AuthError("INVALID_CREDENTIALS", "Invalid username or password")

            if not self._verify_password(password, user.password_hash):
                raise AuthError("INVALID_CREDENTIALS", "Invalid username or password")

            return {
                "user_id": user.id,
                "username": user.username,
            }

        except AuthError:
            raise
        except SQLAlchemyError:
            session.rollback()
            logger.exception("Database error during login")
            raise AuthError("DATABASE_ERROR", "Authentication service error")
        finally:
            session.close()

    def get_user_by_id(self, user_id: int) -> Optional[dict]:
        """שליפת פרטי משתמש בסיסיים לפי מזהה מאומת בשרת."""
        if not isinstance(user_id, int) or user_id <= 0:
            return None

        session: Session = self._session_factory()
        try:
            user_repo = self._user_repo_cls(session)
            user = user_repo.get_by_id(user_id)
            if user is None or not getattr(user, "is_active", False):
                return None
            return {
                "user_id": user.id,
                "username": user.username,
            }
        except SQLAlchemyError:
            session.rollback()
            logger.exception("Database error fetching user by id")
            raise AuthError("DATABASE_ERROR", "Failed to retrieve user")
        finally:
            session.close()