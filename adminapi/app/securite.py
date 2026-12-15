import os
import secrets
from dotenv import load_dotenv
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

load_dotenv()

API_TOKEN_ADMIN = os.environ["API_TOKEN_ADMIN"]
API_TOKEN_READER = os.environ["API_TOKEN_READER"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]

bearer = HTTPBearer(auto_error=False)


def role_de(token: HTTPAuthorizationCredentials | None) -> str:
    if token is not None:
        recu = token.credentials.encode()
        if secrets.compare_digest(recu, API_TOKEN_ADMIN.encode()):
            return "admin"
        if secrets.compare_digest(recu, API_TOKEN_READER.encode()):
            return "lecteur"
    raise HTTPException(
        status_code=401,
        detail="Token absent ou inconnu",
        headers={"WWW-Authenticate": "Bearer"},
    )


def exiger_lecture(token: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    return role_de(token)


def exiger_admin(token: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    role = role_de(token)
    if role != "admin":
        raise HTTPException(status_code=403, detail="Action réservée au rôle admin")
    return role


def exiger_webhook(x_webhook_secret: str | None = Header(default=None)) -> None:
    if x_webhook_secret is None or not secrets.compare_digest(
        x_webhook_secret.encode(), WEBHOOK_SECRET.encode()
    ):
        raise HTTPException(status_code=401, detail="Secret webhook absent ou invalide")
