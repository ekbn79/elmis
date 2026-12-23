# OpenHealth eLMIS

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/ekbn79/elmis?quickstart=1)

Fastest demo: click the button above. The system installs, loads demo data and opens in your browser in a few minutes (see `.devcontainer/README.md`).

An open source electronic logistics management information system (eLMIS) with:

- **Supply chain**: product catalogue (GS1 GTIN), facility hierarchy, stock by batch and expiry, receipts (GS1 scan), issues and transfers, adjustments, physical counts, requisitions with approval, alerts.
- **Dispensing**: prescription queue (local or from an EMR), first-expiry-first-out batch picking, partial dispensing, returns, daily register, refill dates.
- **Patient health service unit**: registration with national ID, appointments and queue numbers, visits with vitals (LOINC) and diagnoses (ICD-10), lab orders and results, referrals, longitudinal patient record, patient self-service.
- **AI**: demand forecasting per facility and product (model selection by backtest, stock-out adjustment, 80% interval, order recommendation) and a nearby-facility finder that ranks by distance, live stock and stock-out risk; redistribution suggestions.
- **Health chain**: append-only, hash-linked ledger of every stock movement and dispense, with verification and batch tracing; patient identities are pseudonymised. Designed to mirror to Hyperledger Fabric.
- **Interoperability**: HL7 FHIR R4 facade (`/fhir`), OpenHIM mediator config, EMR prescription intake (MedicationRequest or transaction Bundle) and MedicationDispense push-back, DHIS2 dataValueSet export.
- **Clients**: React web app and a Flutter mobile app (patients, community health workers, facility staff) with an offline queue.

Licence: Apache 2.0. Every dependency is open source (see the design document for the list).

> This is a working prototype for pilots and demonstrations. Before production: move to Alembic migrations, Keycloak for identity, PostGIS queries for the facility finder, a full security review and local regulatory approval.

## Repository layout

| Path | Contents |
| --- | --- |
| `backend/` | FastAPI service: `app/models.py` (data model), `app/routers/` (REST and FHIR APIs), `app/services/` (stock ledger, forecasting, geo, health chain, FHIR mapping, GS1), `app/seed.py` (demo data), `tests/` |
| `web/` | React + Vite web client (dashboard, stock, dispensing, patients, requisitions, AI forecast, facility finder, health chain) |
| `mobile/` | Flutter app (facility finder, my appointments and medicines, stock, GS1 receiving with offline sync, dispensing, patient registration) |
| `interop/` | OpenHIM mediator registration, DHIS2 mapping, FHIR example bundle |
| `docker-compose.yml` | PostgreSQL/PostGIS + API; optional OpenHIM profile |

## Run locally (development)

```bash
# API
cd backend
pip install -r requirements.txt
python -m app.seed --reset          # demo data (SQLite by default)
uvicorn app.main:app --reload       # http://localhost:8000/docs for the API

# Web client (second terminal)
cd web
npm install
npm run dev                         # http://localhost:5173
```

Demo users (password `openhealth`): `admin`, `central`, `district`, `store`, `dispenser`, `clinician`, `chw`, `auditor`, `patient`.

Run the tests: `cd backend && python -m pytest -q`

## Run with Docker (pilot)

```bash
scripts/setup-env.sh                # writes .env with new random secrets
docker compose up -d --build
docker compose exec openhealth-api python -m app.seed   # optional demo data
# with OpenHIM:  docker compose --profile interop up -d
```

The API serves the web client at http://localhost:8000 and the API docs at http://localhost:8000/docs.

## Builds (GitHub Actions)

Every push to `main` runs `.github/workflows/ci.yml` on GitHub's servers:

| Job | What it does | Output |
| --- | --- | --- |
| API tests | 16 end-to-end tests on SQLite and on PostgreSQL | Pass or fail |
| Web client build | `npm ci` and `vite build` | `web-dist` artifact |
| Android app | Generates the Android project, analyses the Dart code, builds a release APK | `openhealth-android-apk` artifact |
| Docker stack | Generates `.env`, builds and starts PostgreSQL + API, seeds demo data, checks sign-in, chain and FHIR | Image `ghcr.io/ekbn79/elmis:latest` |

Download the APK and web build from the run's page under Actions > Artifacts. Set the repository variable `API_URL` (Settings > Secrets and variables > Actions > Variables) to your server address before building the APK for real use; the default points at a local emulator. The APK is signed with a debug key, so it installs for testing but needs your own signing key before any store release.

To run the published image on a server without building:

```bash
scripts/setup-env.sh
docker pull ghcr.io/ekbn79/elmis:latest
# in docker-compose.yml replace the "build:" line of openhealth-api with: image: ghcr.io/ekbn79/elmis:latest
docker compose up -d
```

## Key endpoints

| Area | Endpoint |
| --- | --- |
| Sign in | `POST /api/v1/auth/token` |
| Stock on hand | `GET /api/v1/stock/{facility_id}` |
| Receive (GS1 scan) | `POST /api/v1/stock/receipts` |
| Offline sync | `POST /api/v1/stock/sync` |
| Dispensing queue | `GET /api/v1/dispensing/queue?facility_id=` |
| Dispense (FEFO) | `POST /api/v1/dispensing/dispense` |
| Visit (vitals, diagnosis, labs, prescription) | `POST /api/v1/encounters` |
| Forecast | `GET /api/v1/ai/forecast/{facility_id}/{product_id}` |
| Nearby facilities (public) | `GET /api/v1/facilities/nearby?lat=&lon=&product_id=` |
| Requisitions | `POST /api/v1/requisitions/generate`, then `/submit`, `/approve`, `/issue`, `/receive` |
| Health chain | `GET /api/v1/chain/verify`, `GET /api/v1/chain/trace/{batch}` |
| FHIR | `GET /fhir/metadata`, `POST /fhir` (transaction), `POST /fhir/MedicationRequest`, `GET /fhir/MedicationDispense` |
| DHIS2 | `GET /api/v1/reports/dhis2/{facility_id}?period=YYYYMM` |

## Connecting an EMR

1. Create an integration account for the EMR (role `clinician`, scoped to the facility) and give it to OpenHIM as the client credential.
2. Import `interop/openhim/mediator.json` (or run `register_mediator.py`) so `/fhir/*` is routed to the API.
3. The EMR posts orders as in `interop/fhir-examples/emr-prescription-bundle.json`. Orders are idempotent by `groupIdentifier`.
4. Set `EMR_SUBSCRIBER_URL` to receive `MedicationDispense` bundles when medicines are handed over.
