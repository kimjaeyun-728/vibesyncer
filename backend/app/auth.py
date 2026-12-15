# [backend/app/auth.py]

import os
import logging
from datetime import datetime, timedelta, timezone
import jwt
from fastapi import HTTPException, status, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv

logger = logging.getLogger(__name__)
# 1. Load environment variables
load_dotenv()

SECRET_KEY = os.getenv("SECRET_KEY")

if not SECRET_KEY or SECRET_KEY == "default-unsafe-key":
    error_msg = "FATAL: SECRET_KEY environment variable is not set or is unsafe"
    logger.critical(error_msg)
    raise ValueError(error_msg)

ALGORITHM = os.getenv("ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_HOURS = int(os.getenv("ACCESS_TOKEN_EXPIRE_HOURS", 24))

# [Change 2] Use HTTPBearer instead of OAuth2PasswordBearer
# This allows a simple "Paste Token" input in Swagger UI
security = HTTPBearer()


def create_access_token(data: dict):
    """
    Generate a JWT access token.
    """
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def decode_access_token(token: str) -> dict:
    """Use the same required claims for HTTP and WebSocket clients."""
    payload = jwt.decode(
        token, SECRET_KEY, algorithms=[ALGORITHM],
        options={"require": ["exp", "user_id", "room_id"]},
    )
    for field in ("user_id", "room_id"):
        value = payload[field]
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            value = int(value)
        if type(value) is not int or value <= 0:
            raise jwt.InvalidTokenError(f"Invalid {field}")
        payload[field] = value
    return payload


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    try:
        return decode_access_token(credentials.credentials)
    except jwt.ExpiredSignatureError:
        detail = "Token has expired"
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
        detail = "Could not validate credentials"
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )
