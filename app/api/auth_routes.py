"""Authentication and admin user management API endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import get_current_user, require_roles
from app.database.models import User
from app.database.session import get_db_session
from app.schemas.auth import (
    LoginRequest,
    TokenResponse,
    UserCreateRequest,
    UserResponse,
    UserUpdateRequest,
)
from app.schemas.common import PaginatedResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication & RBAC"])


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate with email/password and obtain a JWT Bearer token",
)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    return await auth_service.authenticate_user(
        session,
        email=payload.email,
        password=payload.password,
        settings=settings,
    )


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Return the currently authenticated user profile",
)
async def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.get(
    "/users",
    response_model=PaginatedResponse[UserResponse],
    summary="List user accounts (admin only)",
)
async def list_users(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[UserResponse]:
    items, total = await auth_service.list_users(session, limit=limit, offset=offset)
    return PaginatedResponse(
        items=[UserResponse.model_validate(u) for u in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a user account (admin only)",
)
async def create_user(
    payload: UserCreateRequest,
    _admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> UserResponse:
    user = await auth_service.create_user(session, payload)
    return UserResponse.model_validate(user)


@router.patch(
    "/users/{user_id}",
    response_model=UserResponse,
    summary="Update a user role, name, or active status (admin only)",
)
async def update_user(
    user_id: uuid.UUID,
    payload: UserUpdateRequest,
    admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> UserResponse:
    user = await auth_service.update_user(
        session,
        user_id,
        payload,
        acting_admin_id=admin.id,
    )
    return UserResponse.model_validate(user)
