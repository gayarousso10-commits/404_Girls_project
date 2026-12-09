from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path

from sqlalchemy.orm import Session

from file_operations import delete_file, download_file, upload_file


def run_performance_test(
    session: Session,
    owner_id: int,
    db_path: str = "vault.db",
    test_file_path: str | Path | None = None,
    cleanup_after: bool = True,
) -> dict:
    """
    משימה 8:
    א. מעלה קובץ בדיקה בגודל 1 MiB (או קובץ שסופק) ומודד זמן שמירה ושליפה בעזרת time.perf_counter().
    ב. משווה את גודל vault.db לפני ואחרי.
    ג. מוודא שהקובץ שהורד זהה למקור באמצעות hashlib.sha256.
    ד. מנקה את רשומת הבדיקה בסיום (אם cleanup_after=True) כדי לא להשאיר זבל ב-DB.
    """
    print("=== התחלת בדיקת ביצועים ותקינות (משימה 8) ===")

    created_temp = False
    if test_file_path is not None:
        src_path = Path(test_file_path)
        raw_bytes = src_path.read_bytes()
    else:
        one_mib = 1024 * 1024
        raw_bytes = os.urandom(one_mib)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as tmp_file:
            tmp_file.write(raw_bytes)
            src_path = Path(tmp_file.name)
        created_temp = True

    original_hash = hashlib.sha256(raw_bytes).hexdigest()
    file_size = len(raw_bytes)

    try:
        db_file = Path(db_path)
        size_before = db_file.stat().st_size if db_file.exists() else 0

        # א. מדידת זמן שמירה (העלאה + commit)
        start_save = time.perf_counter()
        vault_file = upload_file(
            session=session,
            owner_id=owner_id,
            source_path=src_path,
            folder_path="/benchmarks/",
            auto_commit=True,
        )
        end_save = time.perf_counter()
        save_time = end_save - start_save

        # ב. מדידת גודל vault.db אחרי ההעלאה
        size_after = db_file.stat().st_size if db_file.exists() else 0
        db_growth = size_after - size_before

        # ניקוי הזיכרון הפנימי של ה-Session כדי להבטיח שליפה אמיתית מה-DB
        file_id = vault_file.id
        session.expunge(vault_file)

        # א. מדידת זמן שליפה (הורדה)
        start_fetch = time.perf_counter()
        restored_bytes = download_file(
            session=session,
            file_id=file_id,
            actor_user_id=owner_id,
        )
        end_fetch = time.perf_counter()
        fetch_time = end_fetch - start_fetch

        # ג. השוואת SHA-256
        restored_hash = hashlib.sha256(restored_bytes).hexdigest()
        assert original_hash == restored_hash, "שגיאה: גיבוב SHA-256 אינו תואם למקור!"

        # ד. הדפסת דוח תוצאות
        print(f"זמן שמירת קובץ ({file_size:,} בתים):  {save_time:.6f} שניות")
        print(f"זמן שליפת קובץ ({file_size:,} בתים): {fetch_time:.6f} שניות")
        print(f"גודל DB לפני:                   {size_before:,} בתים")
        print(f"גודל DB אחרי:                   {size_after:,} בתים")
        print(f"הפרש גודל ב-DB:                 {db_growth:,} בתים")
        print(f"אימות SHA-256 תקין:              {original_hash}")
        print("=============================================")

        if cleanup_after:
            delete_file(session=session, file_id=file_id, auto_commit=True)

        return {
            "file_id": file_id,
            "save_time_sec": save_time,
            "fetch_time_sec": fetch_time,
            "size_before_bytes": size_before,
            "size_after_bytes": size_after,
            "db_growth_bytes": db_growth,
            "sha256_match": True,
        }
    finally:
        if created_temp and src_path.exists():
            src_path.unlink()