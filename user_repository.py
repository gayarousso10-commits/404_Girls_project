from typing import Optional
from sqlalchemy import select
from sqlalchemy.orm import Session

# התאימו את הייבוא למבנה המודלים שלכם (למשל from server.models import User)
from models import User


class UserRepository:
    """שכבת גישה לנתוני משתמשים (CRUD בסיסי מול SQLAlchemy)."""

    def __init__(self, session: Session):
        self._session = session

    def get_by_id(self, user_id: int) -> Optional[User]:
        """מחזיר משתמש לפי מזהה ייחודי או None אם לא קיים."""
        stmt = select(User).where(User.id == user_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def get_by_username(self, username: str) -> Optional[User]:
        """מחזיר משתמש לפי שם משתמש או None אם לא קיים."""
        stmt = select(User).where(User.username == username)
        return self._session.execute(stmt).scalar_one_or_none()

    def username_exists(self, username: str) -> bool:
        """בודק האם שם משתמש כבר קיים במערכת."""
        return self.get_by_username(username) is not None

    def create_user(
        self,
        username: str,
        password_hash: str,
        is_active: bool = True,
    ) -> User:
        """
        יוצר אובייקט User חדש ומוסיף אותו ל-Session הנוכחי.
        ה-commit וה-rollback מנוהלים על ידי השכבה הקוראת (Service) במסגרת הטרנזקציה.
        """
        user = User(
            username=username,
            password_hash=password_hash,
            is_active=is_active,
        )
        self._session.add(user)
        self._session.flush()  # מבטיח ש-user.id יאוכלס לפני commit במידת הצורך
        return user

    def set_active_status(self, user_id: int, is_active: bool) -> Optional[User]:
        """מעדכן את סטטוס הפעילות (is_active) של משתמש קיים."""
        user = self.get_by_id(user_id)
        if user is None:
            return None
        user.is_active = is_active
        self._session.flush()
        return user