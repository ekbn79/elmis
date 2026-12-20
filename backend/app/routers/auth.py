from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Role, User
from ..security import audit, create_token, get_current_user, hash_password, require_roles, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class UserOut(BaseModel):
    id: int
    username: str
    full_name: str
    role: Role
    facility_id: int | None
    patient_id: int | None

    model_config = {"from_attributes": True}


class UserIn(BaseModel):
    username: str
    full_name: str
    password: str
    role: Role
    facility_id: int | None = None
    patient_id: int | None = None


@router.post("/token")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalars(select(User).where(User.username == form.username)).first()
    if not user or not user.active or not verify_password(form.password, user.password_hash):
        raise HTTPException(401, "Wrong username or password")
    return {"access_token": create_token(user), "token_type": "bearer", "user": UserOut.model_validate(user)}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserIn, db: Session = Depends(get_db), admin: User = Depends(require_roles(Role.admin))):
    if db.scalars(select(User).where(User.username == body.username)).first():
        raise HTTPException(409, "Username already exists")
    user = User(username=body.username, full_name=body.full_name, password_hash=hash_password(body.password),
                role=body.role, facility_id=body.facility_id, patient_id=body.patient_id)
    db.add(user)
    db.flush()
    audit(db, admin, "create", "user", user.id, {"role": body.role.value})
    db.commit()
    return user
