import secrets
from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Response, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember, WorkspaceRole
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from app.services.demo_seed import seed_demo_workspace

router = APIRouter(prefix="/auth", tags=["auth"])
settings = get_settings()

REFRESH_COOKIE_NAME = "refresh_token"
DEMO_EMAIL = "demo@docusearch.app"


def _cookie_path() -> str:
    return f"{settings.API_V1_PREFIX}/auth"


def _issue_session(user: User, response: Response) -> TokenResponse:
    """Create access JWT + set HTTP-only refresh cookie on the response."""
    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    is_prod = settings.ENVIRONMENT == "production"
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=is_prod,
        samesite="none" if is_prod else "lax",
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path=_cookie_path(),
    )
    return TokenResponse(
        access_token=access_token,
        user=UserResponse.model_validate(user),
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: DbSession,
) -> TokenResponse:
    """Register a new user and provision their default personal workspace."""
    email = payload.email.lower()
    existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name.strip(),
    )
    db.add(user)
    await db.flush()

    workspace = Workspace(name=f"{user.full_name}'s Workspace", created_by=user.id)
    db.add(workspace)
    await db.flush()

    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))
    await db.commit()
    await db.refresh(user)
    return _issue_session(user, response)


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    response: Response,
    db: DbSession,
) -> TokenResponse:
    """Authenticate with email and password, returning access JWT + refresh cookie."""
    email = payload.email.lower()
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is inactive")
    return _issue_session(user, response)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_access_token(
    response: Response,
    db: DbSession,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE_NAME)] = None,
) -> TokenResponse:
    """Issue a fresh access token (and rotate refresh cookie) using the HTTP-only cookie."""
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing refresh token cookie",
        )
    try:
        user_id = decode_token(refresh_token, expected_type="refresh")
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    return _issue_session(user, response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    """Clear the HTTP-only refresh token cookie."""
    is_prod = settings.ENVIRONMENT == "production"
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=_cookie_path(),
        secure=is_prod,
        samesite="none" if is_prod else "lax",
    )


@router.post("/demo", response_model=TokenResponse)
async def demo_login(
    response: Response,
    db: DbSession,
) -> TokenResponse:
    """One-click demo login: idempotently creates and signs into the Demo Workspace."""
    user = (await db.execute(select(User).where(User.email == DEMO_EMAIL))).scalar_one_or_none()
    if user is None:
        user = User(
            email=DEMO_EMAIL,
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            full_name="Demo User",
        )
        db.add(user)
        await db.flush()

        workspace = Workspace(name="Demo Workspace", created_by=user.id)
        db.add(workspace)
        await db.flush()

        db.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
        )
        await db.commit()
        await db.refresh(user)
    else:
        workspace = (
            await db.execute(
                select(Workspace)
                .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                .where(WorkspaceMember.user_id == user.id)
                .order_by(Workspace.created_at.asc())
            )
        ).scalars().first()

    if workspace is not None:
        await seed_demo_workspace(db, workspace.id, user.id)

    return _issue_session(user, response)


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: CurrentUser) -> UserResponse:
    """Return the currently authenticated user's profile."""
    return UserResponse.model_validate(current_user)
