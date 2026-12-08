from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import User


def create_user(
    session: Session,
    username: str,
    password_hash: str,
    is_active: bool = True,
    auto_commit: bool = False,
) -> User:
    """יוצרת משתמש חדש עם גיבוב סיסמה (ללא סיסמה גלויה) ומבצעת rollback בכפילות."""
    clean_username = username.strip()
    if not clean_username:
        raise ValueError("שם משתמש לא יכול להיות ריק")
    if not password_hash or not password_hash.strip():
        raise ValueError("חובה לספק גיבוב סיסמה תקין; אין לשמור סיסמה גלויה")

    user = User(
        username=clean_username,
        password_hash=password_hash,
        is_active=is_active,
    )
    session.add(user)
    try:
        session.flush()
        if auto_commit:
            session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ValueError(f"שם המשתמש '{clean_username}' כבר קיים במערכת") from exc
    return user


def get_user_by_id(session: Session, user_id: int) -> User | None:
    return session.get(User, user_id)


def get_user_by_username(session: Session, username: str) -> User | None:
    stmt = select(User).where(User.username == username.strip())
    return session.scalar(stmt)


def set_user_active(
    session: Session,
    user_id: int,
    is_active: bool,
    auto_commit: bool = False,
) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise ValueError(f"משתמש עם מזהה {user_id} לא נמצא")
    user.is_active = is_active
    session.flush()
    if auto_commit:
        session.commit()
    return user