"""Facility registry and product catalogue."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Facility, FacilityLevel, Product, Role, User
from ..security import audit, get_current_user, require_roles

router = APIRouter(prefix="/api/v1", tags=["reference data"])


class FacilityIn(BaseModel):
    code: str
    name: str
    level: FacilityLevel
    parent_id: int | None = None
    district: str | None = None
    region: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    phone: str | None = None
    opening_hours: str | None = None
    open_24h: bool = False
    dispenses: bool = True


class FacilityOut(FacilityIn):
    id: int
    active: bool
    model_config = {"from_attributes": True}


class ProductIn(BaseModel):
    code: str
    name: str
    gtin: str | None = None
    atc_code: str | None = None
    dosage_form: str | None = None
    strength: str | None = None
    dispensing_unit: str = "each"
    pack_size: int = 1
    program: str | None = None
    min_months: float = 1.0
    max_months: float = 3.0
    tracer: bool = False


class ProductOut(ProductIn):
    id: int
    active: bool
    model_config = {"from_attributes": True}


@router.get("/facilities", response_model=list[FacilityOut])
def list_facilities(q: str | None = None, level: FacilityLevel | None = None, district: str | None = None,
                    db: Session = Depends(get_db)):
    """Public: the facility registry is open so patients can find services without logging in."""
    stmt = select(Facility).where(Facility.active.is_(True)).order_by(Facility.name)
    if q:
        stmt = stmt.where(or_(Facility.name.ilike(f"%{q}%"), Facility.code.ilike(f"%{q}%")))
    if level:
        stmt = stmt.where(Facility.level == level)
    if district:
        stmt = stmt.where(Facility.district == district)
    return list(db.scalars(stmt))


@router.get("/facilities/{facility_id}", response_model=FacilityOut)
def get_facility(facility_id: int, db: Session = Depends(get_db)):
    f = db.get(Facility, facility_id)
    if not f:
        raise HTTPException(404, "Facility not found")
    return f


@router.post("/facilities", response_model=FacilityOut, status_code=201)
def create_facility(body: FacilityIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles(Role.central_pharmacist))):
    if db.scalars(select(Facility).where(Facility.code == body.code)).first():
        raise HTTPException(409, "Facility code exists")
    f = Facility(**body.model_dump())
    db.add(f)
    db.flush()
    audit(db, user, "create", "facility", f.id)
    db.commit()
    return f


@router.get("/products", response_model=list[ProductOut])
def list_products(q: str | None = None, program: str | None = None, db: Session = Depends(get_db)):
    stmt = select(Product).where(Product.active.is_(True)).order_by(Product.name)
    if q:
        stmt = stmt.where(or_(Product.name.ilike(f"%{q}%"), Product.code.ilike(f"%{q}%"), Product.gtin == q))
    if program:
        stmt = stmt.where(Product.program == program)
    return list(db.scalars(stmt))


@router.get("/products/gtin/{gtin}", response_model=ProductOut)
def product_by_gtin(gtin: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Used by the mobile scanner after decoding a GS1 DataMatrix (AI 01)."""
    p = db.scalars(select(Product).where(Product.gtin == gtin.zfill(14))).first()
    if not p:
        raise HTTPException(404, "No product with this GTIN")
    return p


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(body: ProductIn, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(Role.central_pharmacist))):
    if db.scalars(select(Product).where(Product.code == body.code)).first():
        raise HTTPException(409, "Product code exists")
    p = Product(**body.model_dump())
    db.add(p)
    db.flush()
    audit(db, user, "create", "product", p.id)
    db.commit()
    return p
