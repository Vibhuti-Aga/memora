from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from knowledge_assistant.config import Settings
from knowledge_assistant.services.auth import scoped_settings, session_user

bearer = HTTPBearer(auto_error=False)


def account(request: Request, auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if auth:
        user = session_user(request.app.state.settings, auth.credentials)
        if user:
            return user
    raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})


def get_settings(request: Request, user=Depends(account)) -> Settings:
    return scoped_settings(request.app.state.settings, user[0], user[1], user[2], user[4])
