from dataclasses import dataclass
from enum import Enum
import threading
from typing import Optional
import uuid


class SessionState(str, Enum):
    """מצבי התחברות אפשריים לפי דף העבודה."""

    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    AUTHENTICATED = "AUTHENTICATED"


@dataclass
class SessionData:
    """מידע מצב עבור חיבור/סשן בודד (אינו שומר SQLAlchemy Session)."""

    session_id: str
    state: SessionState = SessionState.NOT_AUTHENTICATED
    user_id: Optional[int] = None
    username: Optional[str] = None


class SessionManager:
    """
    מנהל מצב התחברות Thread-Safe בצד השרת.
    כל חיבור/סשן מקבל מזהה ייחודי, והזהות המאומתת נקבעת בשרת בלבד
    ולא מתוך נתונים שנשלחו מהלקוח.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, SessionData] = {}

    def create_session(self, session_id: Optional[str] = None) -> str:
        """יוצר רשומת מצב חדשה במצב NOT_AUTHENTICATED ומחזיר את מזהה הסשן."""
        sid = session_id or str(uuid.uuid4())
        with self._lock:
            self._sessions[sid] = SessionData(
                session_id=sid,
                state=SessionState.NOT_AUTHENTICATED,
                user_id=None,
                username=None,
            )
        return sid

    def get_session(self, session_id: str) -> Optional[SessionData]:
        """מחזיר עותק/מידע של הסשן אם קיים."""
        with self._lock:
            data = self._sessions.get(session_id)
            if data is None:
                return None
            return SessionData(
                session_id=data.session_id,
                state=data.state,
                user_id=data.user_id,
                username=data.username,
            )

    def authenticate(self, session_id: str, user_id: int, username: str) -> None:
        """
        מעביר סשן קיים למצב AUTHENTICATED לאחר אימות מוצלח ב-AuthService.
        משתמש ב-user_id המאומת מהשרת בלבד.
        """
        if not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("Invalid authenticated user_id")

        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                session = SessionData(session_id=session_id)
                self._sessions[session_id] = session

            session.state = SessionState.AUTHENTICATED
            session.user_id = user_id
            session.username = username

    def logout(self, session_id: str) -> None:
        """
        מבצע התנתקות: מנקה את הזהות ומחזיר את הסשן למצב NOT_AUTHENTICATED.
        לאחר Logout, בקשות לפעולות מוגנות יידחו.
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.state = SessionState.NOT_AUTHENTICATED
                session.user_id = None
                session.username = None

    def remove_session(self, session_id: str) -> None:
        """מנקה ומסיר סשן בעת סגירת חיבור או ניתוק לקוח."""
        with self._lock:
            self._sessions.pop(session_id, None)

    def is_authenticated(self, session_id: str) -> bool:
        """בודק האם הסשן נמצא כרגע במצב AUTHENTICATED."""
        with self._lock:
            session = self._sessions.get(session_id)
            return bool(
                session is not None
                and session.state == SessionState.AUTHENTICATED
                and session.user_id is not None
            )

    def get_authenticated_user_id(self, session_id: str) -> Optional[int]:
        """
        מחזיר את מזהה המשתמש המאומת עבור הסשן בלבד, או None אם אינו מחובר.
        אין לקבל user_id מהלקוח ולהעביר אותו לכאן.
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if (
                session is None
                or session.state != SessionState.AUTHENTICATED
                or session.user_id is None
            ):
                return None
            return session.user_id