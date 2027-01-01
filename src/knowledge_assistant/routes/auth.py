from fastapi import APIRouter, Depends, Request, Response

from knowledge_assistant.routes.dependencies import account
from knowledge_assistant.routes.errors import translate_errors
from knowledge_assistant.schemas.auth import Credentials, ProfileName, Registration
from knowledge_assistant.services import auth as service

router = APIRouter(prefix="/auth")


def client_host(request: Request) -> str:
    return request.client.host if request.client else "local"


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with translate_errors():
        return service.register(body, request.app.state.settings, client_host(request))


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with translate_errors():
        return service.login(body, request.app.state.settings, client_host(request))


@router.get("/me")
def me(user=Depends(account)):
    return {"username": user[2], "display_name": user[4]}


@router.patch("/me")
def update_name(body: ProfileName, request: Request, user=Depends(account)):
    with translate_errors():
        return service.update_name(body, request.app.state.settings, user)


@router.post("/logout", status_code=204)
def logout(request: Request, user=Depends(account)):
    service.logout(request.app.state.settings, user)
    return Response(status_code=204)
