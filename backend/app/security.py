from datetime import datetime, timedelta, timezone
import unicodedata
import jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import User

pwd_context = CryptContext(schemes=["bcrypt_sha256"], deprecated="auto")
bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return pwd_context.verify(password, hashed)


def _normalize_verification_answer(answer: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", answer).split()).casefold()


def hash_verification_answer(answer: str) -> str:
    return pwd_context.hash(_normalize_verification_answer(answer))


def verify_verification_answer(answer: str, hashed: str) -> bool:
    return pwd_context.verify(_normalize_verification_answer(answer), hashed)


def _normalize_join_code(code: str) -> str:
    return "".join(unicodedata.normalize("NFKC", code).split()).casefold()


def hash_join_code(code: str) -> str:
    return pwd_context.hash(_normalize_join_code(code))


def verify_join_code(code: str, hashed: str) -> bool:
    return pwd_context.verify(_normalize_join_code(code), hashed)


def create_token(user_id: int) -> str:
    return jwt.encode({"sub": str(user_id), "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expiry_minutes)}, settings.jwt_secret, algorithm="HS256")


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not creds:
        raise HTTPException(401, "Sign in required")
    try:
        user_id = int(jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])["sub"])
    except Exception:
        raise HTTPException(401, "Invalid or expired token")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(401, "User no longer exists")
    return user
