"""User service for authentication and profile management."""

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.apple_auth import AppleIdentity
from app.core.config import settings
from app.core.exceptions import AppException, ForbiddenError, UnauthorizedError
from app.models.user import User
from app.repositories.pending_apple_link import PendingAppleLinkRepository
from app.repositories.user import UserRepository
from app.schemas.user import AppleLinkStatus, TokenResponse, UserCreate, UserResponse, UserUpdate
from app.services.auth import AuthService


def require_registration_open() -> None:
    """Close password sign-up entirely once household access is configured."""
    if settings.apple_household_emails:
        raise ForbiddenError(
            code="REGISTRATION_CLOSED",
            message=(
                "Account registration is closed. Sign in with Apple or use your existing account."
            ),
        )


class UserService:
    """
    User service handling registration, authentication, and profile management.

    Converts ORM models to DTOs. Never returns password_hash.

    Example:
        ```python
        async with async_session() as session:
            service = UserService(session)
            user = await service.create(UserCreate(email="...", password="..."))
        ```
    """

    def __init__(self, session: AsyncSession) -> None:
        """
        Initialize user service with database session.

        Args:
            session: SQLAlchemy async session for database operations
        """
        self.session = session
        self.repo = UserRepository(session)
        self.auth = AuthService()

    async def create(self, data: UserCreate, *, commit: bool = True) -> UserResponse:
        """
        Register a new user with email and password.

        Validates email uniqueness, hashes password, and creates user record.
        Never stores plain text passwords.

        Args:
            data: User registration data (email and password)
            commit: Set to false when the caller owns the transaction.

        Returns:
            UserResponse DTO with user details (no password_hash)

        Raises:
            ForbiddenError: If household access is configured
            ValueError: If email already exists

        Example:
            ```python
            user = await service.create(UserCreate(
                email="alice@example.com",
                password="secure_password_123"
            ))
            print(f"Created user: {user.email}")
            ```

        Note:
            Password is hashed using bcrypt before storage.
            Email uniqueness is enforced at application and database level.
        """
        require_registration_open()
        email = data.email

        # Preserve legacy registration behavior when the allowlist is empty.
        if await self.repo.exists_by_email(email):
            raise ValueError(f"Email already registered: {data.email}")

        # Hash password before storage
        password_hash = self.auth.hash_password(data.password)

        # Create user in database
        user = await self.repo.create(
            {"email": email, "password_hash": password_hash}, commit=commit
        )

        # Convert ORM model to DTO
        return UserResponse(
            id=user.id,
            email=user.email,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    async def authenticate(
        self, email: str, password: str
    ) -> tuple[UserResponse, TokenResponse] | None:
        """
        Authenticate user with email and password, returning user and JWT token.

        Verifies password against stored hash and generates access token on success.

        Args:
            email: User email address
            password: Plain text password to verify

        Returns:
            Tuple of (UserResponse, TokenResponse) if authentication succeeds,
            None if credentials are invalid

        Example:
            ```python
            result = await service.authenticate(
                email="alice@example.com",
                password="secure_password_123"
            )

            if result:
                user, token = result
                print(f"Login successful: {user.email}")
            else:
                print("Invalid credentials")
            ```

        Note:
            - Returns None (not exception) for invalid credentials
            - Token expires in 24 hours by default
            - Password verification uses constant-time comparison
        """
        # Get user by email
        user = await self.repo.get_by_email(email)
        normalized_email = email.lower()
        if (
            user is None
            and normalized_email != email
            and normalized_email in settings.apple_household_emails
        ):
            user = await self.repo.get_by_email(normalized_email)
        if user is None:
            return None

        # Verify password
        if not self.auth.verify_password(password, user.password_hash):
            return None

        return self._authenticated_session(user)

    async def authenticate_apple(
        self, identity: AppleIdentity, setup_code: SecretStr | None = None
    ) -> tuple[UserResponse, TokenResponse] | None:
        user = await self.repo.resolve_apple_user(identity.subject, identity.verified_email)
        if user is None:
            code = setup_code.get_secret_value() if setup_code else None
            user = await PendingAppleLinkRepository(self.session).consume(identity.subject, code)
            await self.session.commit()
        if user is None:
            return None
        return self._authenticated_session(user)

    async def _apple_account(self, user_id: int) -> User:
        user = await self.repo.get_apple_account(user_id)
        if user is None:
            raise UnauthorizedError("USER_NOT_FOUND", "Authenticated user not found")
        return user

    async def apple_link_status(self, user_id: int) -> AppleLinkStatus:
        user = await self._apple_account(user_id)
        linked = user.apple_subject is not None
        return AppleLinkStatus(
            linked=linked,
            can_unlink=linked and self.auth.has_usable_password(user.password_hash),
        )

    async def link_apple(self, user_id: int, identity: AppleIdentity) -> AppleLinkStatus:
        await self._apple_account(user_id)
        user = await self.repo.link_apple_subject(user_id, identity.subject)
        if user is None:
            raise AppException("APPLE_LINK_CONFLICT", "This account or Apple ID is already linked", 409)
        await self.session.commit()
        return AppleLinkStatus(linked=True, can_unlink=self.auth.has_usable_password(user.password_hash))

    async def unlink_apple(self, user_id: int) -> AppleLinkStatus:
        user = await self._apple_account(user_id)
        if not self.auth.has_usable_password(user.password_hash) or not (
            await self.repo.unlink_apple_subject(user_id, user.password_hash)
        ):
            raise AppException("APPLE_PASSWORD_REQUIRED", "Set a usable password before unlinking Apple", 409)
        await self.session.commit()
        return AppleLinkStatus(linked=False, can_unlink=False)

    def _authenticated_session(self, user: User) -> tuple[UserResponse, TokenResponse]:
        access_token = self.auth.create_access_token(user_id=user.id)

        # Convert ORM model to DTO
        user_dto = UserResponse(
            id=user.id,
            email=user.email,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

        # Create token response (24 hours = 86400 seconds)
        token_dto = TokenResponse(access_token=access_token, expires_in=86400)

        return user_dto, token_dto

    async def get(self, user_id: int) -> UserResponse | None:
        """
        Get user by ID.

        Args:
            user_id: User ID to retrieve

        Returns:
            UserResponse DTO if found, None otherwise

        Example:
            ```python
            user = await service.get(user_id=42)
            if user:
                print(f"Found user: {user.email}")
            else:
                print("User not found")
            ```

        Note:
            Never returns password_hash field.
        """
        user = await self.repo.get(user_id)
        if user is None:
            return None

        return UserResponse(
            id=user.id,
            email=user.email,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    async def get_by_email(self, email: str) -> UserResponse | None:
        """
        Get user by email address.

        Args:
            email: Email address to search for (case-sensitive)

        Returns:
            UserResponse DTO if found, None otherwise

        Example:
            ```python
            user = await service.get_by_email("alice@example.com")
            if user:
                print(f"Found user ID: {user.id}")
            ```

        Note:
            Email comparison is case-sensitive.
            Never returns password_hash field.
        """
        user = await self.repo.get_by_email(email)
        if user is None:
            return None

        return UserResponse(
            id=user.id,
            email=user.email,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    async def update(self, user_id: int, data: UserUpdate) -> UserResponse | None:
        """
        Update user profile.

        Currently supports updating email address only.
        Future: Add profile fields (name, avatar_url, etc.)

        Args:
            user_id: User ID to update
            data: Update data (currently only email)

        Returns:
            Updated UserResponse DTO if user found, None otherwise

        Raises:
            ForbiddenError: If either address is protected or the account is linked to Apple
            ValueError: If new email already exists for different user

        Example:
            ```python
            user = await service.update(
                user_id=42,
                data=UserUpdate(email="newemail@example.com")
            )
            if user:
                print(f"Updated email: {user.email}")
            ```

        Note:
            - Only updates provided fields (partial update)
            - Email uniqueness is validated before update
            - Returns None if user not found
        """
        # Check user exists
        existing_user = await self.repo.get(user_id)
        if existing_user is None:
            return None

        # Build update dict (only non-None fields)
        update_data = {}
        if data.email is not None and data.email != existing_user.email:
            household_emails = settings.apple_household_emails
            if (
                existing_user.apple_subject is not None
                or existing_user.email.strip().lower() in household_emails
                or data.email.strip().lower() in household_emails
            ):
                raise ForbiddenError(
                    code="PROFILE_EMAIL_LOCKED",
                    message="This email change is unavailable",
                )
            if await self.repo.exists_by_email(data.email):
                raise ValueError(f"Email already registered: {data.email}")
            update_data["email"] = data.email

        # Update user if there are changes
        if update_data:
            updated_user = await self.repo.update(user_id, update_data)
            if updated_user is None:
                # Should not happen since we checked existence, but handle gracefully
                return None
            user = updated_user
        else:
            user = existing_user

        # Convert ORM model to DTO
        return UserResponse(
            id=user.id,
            email=user.email,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    async def delete(self, user_id: int) -> bool:
        """
        Delete a user account.

        Permanently deletes a user account and all associated data.
        This operation is irreversible.

        Args:
            user_id: User ID to delete

        Returns:
            True if user was deleted, False if user not found

        Example:
            ```python
            deleted = await service.delete(user_id=42)
            if deleted:
                print("User deleted successfully")
            else:
                print("User not found")
            ```

        Note:
            - Deletion is permanent and cannot be undone
            - Should be used with caution
        """
        return await self.repo.delete(user_id)
