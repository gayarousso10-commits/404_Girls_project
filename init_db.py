
from database import Base, engine
from models import User, VaultFile, FilePermission


def init_db():
    """אתחול מסד הנתונים ויצירת הטבלאות."""

    Base.metadata.create_all(engine)
    print("Database initialized successfully!")


if __name__ == "__main__":
    init_db()
