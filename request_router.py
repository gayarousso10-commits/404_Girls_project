from sqlalchemy.orm import Session
from auth_service import AuthService, AuthError


class RequestRouter:
    def __init__(self, auth_service: AuthService | None = None) -> None:
        self.auth_service = auth_service or AuthService()

    def handle_request(
        self,
        request: dict,
        db: Session,
        client_handler,
    ) -> dict:
        action = request.get("action")
        data = request.get("data") or {}

        try:
            if action == "REGISTER":
                result = self.auth_service.register(
                    db,
                    data.get("username"),
                    data.get("password"),
                )
                return {
                    "status": "success",
                    "data": {"username": result["username"]},
                }

            elif action == "LOGIN":
                result = self.auth_service.login(
                    db,
                    data.get("username"),
                    data.get("password"),
                )
                # שמירת הזהות בצד השרת בלבד
                client_handler.authenticated_user_id = result["user_id"]
                return {
                    "status": "success",
                    "data": {"username": result["username"]},
                }

            elif action == "LOGOUT":
                client_handler.authenticated_user_id = None
                return {
                    "status": "success",
                    "data": {"message": "Logged out"},
                }

            # כאן שאר חברי הצוות יוסיפו את הפקודות שלהם (UPLOAD_FILE, LIST_MY_FILES וכו')

            return {
                "status": "error",
                "error_code": "UNKNOWN_ACTION",
                "message": f"Unknown action: {action}",
            }

        except AuthError as exc:
            return {
                "status": "error",
                "error_code": exc.error_code,
                "message": exc.message,
            }