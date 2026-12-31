"""Authentication and RBAC user management service."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnauthorizedError
from app.core.security import create_access_token, hash_password, verify_password
from app.database.models import User
from app.schemas.auth import TokenResponse, UserCreateRequest, UserResponse, UserUpdateRequest


async def authenticate_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    settings: Settings,
) -> TokenResponse:
    """Validate credentials and issue a signed JWT access token."""
    normalized_email = email.strip().lower()
    user = (
        await session.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if user is None or not verify_password(password, user.hashed_password):
        raise UnauthorizedError("Invalid email or password")
    if not user.is_active:
        raise UnauthorizedError("User account is deactivated")

    token, expires_in = create_access_token(user=user, settings=settings)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserResponse.model_validate(user),
    )


async def list_users(
    session: AsyncSession,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[User], int]:
    total = int((await session.execute(select(func.count(User.id)))).scalar_one())
    stmt = select(User).order_by(User.created_at.desc()).limit(limit).offset(offset)
    users = list((await session.execute(stmt)).scalars().all())
    return users, total


async def create_user(
    session: AsyncSession,
    payload: UserCreateRequest,
) -> User:
    existing = (
        await session.execute(select(User.id).where(User.email == payload.email))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(f"User with email '{payload.email}' already exists.")

    user = User(
        email=payload.email,
        full_name=payload.full_name.strip(),
        hashed_password=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def update_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    payload: UserUpdateRequest,
    *,
    acting_admin_id: uuid.UUID,
) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise NotFoundError("User", user_id)

    if payload.is_active is False and user.id == acting_admin_id:
        raise ConflictError("Admins cannot deactivate their own account.")

    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active

    await session.commit()
    await session.refresh(user)
    return user


async def upsert_demo_users(session: AsyncSession, settings: Settings) -> int:
    """Idempotently seed local demo users for analyst, manager, and admin roles."""
    if settings.app_env == "production" or not settings.seed_demo_users:
        return 0

    demo_specs = [
        (
            "analyst@procureai.demo",
            "Priya Sharma",
            settings.demo_analyst_password,
            "analyst",
        ),
        (
            "manager@procureai.demo",
            "Vikram Mehta",
            settings.demo_manager_password,
            "procurement_manager",
        ),
        (
            "admin@procureai.demo",
            "Ananya Rao",
            settings.demo_admin_password,
            "admin",
        ),
    ]
    created = 0
    for email, full_name, password, role in demo_specs:
        existing = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                User(
                    email=email,
                    full_name=full_name,
                    hashed_password=hash_password(password),
                    role=role,
                    is_active=True,
                )
            )
            created += 1
        else:
            existing.full_name = full_name
            existing.role = role
            existing.is_active = True
    await session.flush()
    return created
