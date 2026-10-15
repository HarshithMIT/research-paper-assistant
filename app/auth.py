import uuid

from fastapi import Depends, Request
from fastapi_users import BaseUserManager, FastAPIUsers, UUIDIDMixin, exceptions, schemas
from fastapi_users.authentication import AuthenticationBackend, CookieTransport
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from fastapi_users.db import SQLAlchemyUserDatabase
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase
from sqlalchemy import delete

from .db import get_session
from .models import AccessToken, Mail, User


class UserRead(schemas.BaseUser[uuid.UUID]):
    pass


class UserCreate(schemas.BaseUserCreate):
    pass


async def user_db(session=Depends(get_session)):
    yield SQLAlchemyUserDatabase(session, User)


class UserManager(UUIDIDMixin, BaseUserManager[User, uuid.UUID]):
    reset_password_token_lifetime_seconds = 1800

    async def validate_password(self, password, user):
        if not 12 <= len(password) <= 128:
            raise exceptions.InvalidPasswordException(reason="Use a password of 12 to 128 characters.")

    async def on_after_forgot_password(self, user, token, request=None):
        # This build cannot send email; the local mailbox is read with a CLI only.
        session = self.user_db.session
        await session.execute(delete(Mail).where(Mail.recipient == user.email))
        session.add(Mail(recipient=user.email, token=token))
        await session.commit()

    async def on_after_reset_password(self, user, request=None):
        session = self.user_db.session
        await session.execute(delete(AccessToken).where(AccessToken.user_id == user.id))
        await session.execute(delete(Mail).where(Mail.recipient == user.email))
        await session.commit()


async def user_manager(request: Request, database=Depends(user_db)):
    manager = UserManager(database)
    secret = request.app.state.settings.auth_secret.get_secret_value()
    manager.reset_password_token_secret = secret
    manager.verification_token_secret = secret
    yield manager


async def database_strategy(request: Request, session=Depends(get_session)):
    return DatabaseStrategy(SQLAlchemyAccessTokenDatabase(session, AccessToken),
                            lifetime_seconds=request.app.state.settings.session_seconds)


cookie = CookieTransport(cookie_name="rpa_session", cookie_max_age=28800,
                         cookie_secure=False, cookie_httponly=True, cookie_samesite="strict")
backend = AuthenticationBackend(name="session", transport=cookie, get_strategy=database_strategy)
users = FastAPIUsers[User, uuid.UUID](user_manager, [backend])
current_user = users.current_user(active=True)
