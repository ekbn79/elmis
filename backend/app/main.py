"""OpenHealth eLMIS API entry point."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import Base, engine
from .routers import ai, auth, chain, dispensing, fhir_api, patients, reference, reports, requisitions, stock


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Development convenience. Production uses Alembic migrations instead.
    Base.metadata.create_all(engine)
    yield


app = FastAPI(
    title=settings.app_name, version=settings.version, lifespan=lifespan,
    description="Open source eLMIS with dispensing, patient health services, FHIR R4 / OpenHIM interoperability, "
                "AI forecasting and facility finder, and a tamper-evident health chain.",
)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])

# ai first: /api/v1/facilities/nearby must match before /api/v1/facilities/{id}
for r in (ai, auth, reference, stock, requisitions, patients, dispensing, chain, reports, fhir_api):
    app.include_router(r.router)


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "app": settings.app_name, "version": settings.version}


# Serve the built web client (web/dist) from the same origin when present
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def web_index():
        return FileResponse(WEB_DIST / "index.html")
