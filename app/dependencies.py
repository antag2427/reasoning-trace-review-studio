import hmac

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.security import read_session

_GET_DB_DEPENDENCY = Depends(get_db)

def current_user(request: Request, db: Session = _GET_DB_DEPENDENCY) -> User:
    token = request.cookies.get("rtrs_session")
    data = read_session(token) if token else None
    if not data:
        raise HTTPException(status_code=401, detail="Authentication required.")
    user = db.get(User, data["sub"])
    if not user or not user.is_active or user.account_type != "local_account" or user.session_version != data["sv"]:
        raise HTTPException(status_code=401, detail="Session is no longer valid.")
    return user


_CURRENT_USER_DEPENDENCY = Depends(current_user)

def admin_user(user: User = _CURRENT_USER_DEPENDENCY) -> User:
    if user.role != "admin": raise HTTPException(status_code=403, detail="Administrator access required.")
    return user


def require_csrf(request: Request) -> None:
    cookie = request.cookies.get("rtrs_csrf")
    header = request.headers.get("x-csrf-token")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")


def annotation_user(user: User = _CURRENT_USER_DEPENDENCY) -> User:
    if user.role not in {"annotator", "admin"}:
        raise HTTPException(status_code=403, detail="Annotator access required.")
    return user


def adjudicator_user(user: User = _CURRENT_USER_DEPENDENCY) -> User:
    if user.role not in {"adjudicator", "admin"}:
        raise HTTPException(status_code=403, detail="Adjudicator access required.")
    return user
