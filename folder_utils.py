from __future__ import annotations


def normalize_folder_path(path: str | None) -> str:
    """
    מנרמל נתיב תיקייה לוגי לפורמט אחיד:
    - תיקיית שורש מוחזרת כ-"/"
    - תיקיות פנימיות מוחזרות כ-"/שם/תת-שם/" (מתחיל ומסתיים ב-"/" ללא כפילויות)
    """
    if path is None:
        return "/"

    cleaned = path.strip().replace("\\", "/")
    if not cleaned or cleaned == "/":
        return "/"

    parts = [part.strip() for part in cleaned.split("/") if part.strip()]
    if not parts:
        return "/"

    for part in parts:
        if part in {".", ".."}:
            raise ValueError(f"נתיב תיקייה לא תקין: {path!r}")

    return "/" + "/".join(parts) + "/"