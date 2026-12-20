"""Authentication (JWT bearer tokens) and role/facility authorisation.

In production, replace token issuing with Keycloak (OIDC) and validate its tokens here;
the role and facility claims are read the same way.
"""
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import AuditLog, Role, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")

STAFF_ROLES = {
    Role.clinician, Role.dispenser, Role.store_officer, Role.district_pharmacist,
    Role.central_pharmacist, Role.admin, Role.chw,
}
# Roles that may see stock and patients across facilities
WIDE_ROLES = {Role.district_pharmacist, Role.central_pharmacist, Role.admin, Role.auditor}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def create_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role.value,
        "facility_id": user.facility_id,
        "patient_id": user.patient_id,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expiry_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    unauthorised = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                                 headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        raise unauthorised
    user = db.get(User, int(claims["sub"]))
    if not user or not user.active:
        raise unauthorised
    return user


def require_roles(*roles: Role):
    allowed = set(roles)

    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role != Role.admin and user.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Role {user.role.value} cannot do this")
        return user

    return checker


def check_facility_access(user: User, facility_id: int) -> None:
    """Facility-scoped staff may only act on their own facility."""
    if user.role in WIDE_ROLES:
        return
    if user.facility_id != facility_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to this facility")


def audit(db: Session, user: User | None, action: str, entity: str, entity_id, detail: dict | None = None,
          request: Request | None = None) -> None:
    client = request.headers.get("user-agent", "")[:120] if request else None
    db.add(AuditLog(user_id=user.id if user else None, action=action, entity=entity,
                    entity_id=str(entity_id) if entity_id is not None else None, detail=detail, client=client))
