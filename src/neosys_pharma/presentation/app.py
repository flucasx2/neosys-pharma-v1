from neosys_pharma.presentation import facturation_organisme_api, promotions_api, package_composition_api
from neosys_pharma.presentation import fournisseurs_api, reapprovisionnement_api, commandes_fournisseur_api, receptions_api, retours_fournisseur_api, factures_fournisseur_api, approvisionnement_fournisseur_api, import_dossier_api, import_expedition_api, import_paiement_api, import_frais_api
from neosys_pharma.presentation import creance_api
from neosys_pharma.presentation import tarification_api, import_catalogue_api, stock_api, vente_api, proforma_api, caisse_api, regularisation_api, client_api, encaissement_groupe_api, tiers_payants_api
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from neosys_pharma.presentation.organisation_api import router
from neosys_pharma.presentation.equipement_api import router as equipement_router


from neosys_pharma.presentation.securite_api import router as securite_router


from neosys_pharma.presentation.authentification_api import router as auth_router
from neosys_pharma.presentation.acces import require_access
from neosys_pharma.presentation.catalogue_api import router as catalogue_router
from neosys_pharma.presentation.monnaie_api import router as monnaie_router
from neosys_pharma.application.monnaie_service import FrankfurterIndicatif, MonnaieService
from neosys_pharma.infrastructure.database import SessionLocal
from neosys_pharma.infrastructure.monnaie_models import OrganisationMonnaieModel
from sqlalchemy import select

logger = logging.getLogger(__name__)


def _refresh_indicative_rates_once():
    if os.getenv("NEOSYS_FX_PROVIDER_ENABLED", "false").lower() != "true":
        return
    session = SessionLocal()
    try:
        organisations = list(session.scalars(select(OrganisationMonnaieModel.organisation_id)))
        # Close the catalogue read transaction before making any provider call.
        session.rollback()
        provider = FrankfurterIndicatif()
        for organisation_id in organisations:
            acquired = []
            for source in ("XAF", "EUR", "USD", "CNY"):
                try:
                    values = provider.recuperer_tous(
                        source, [target for target in ("XAF", "EUR", "USD", "CNY") if target != source])
                    acquired.extend((source, target, value, value_date)
                                    for target, value, value_date in values)
                except Exception:
                    logger.warning("P1 indicative exchange rate refresh failed for one source; cache retained", exc_info=True)
            if not acquired:
                continue
            try:
                count = MonnaieService(session).enregistrer_paires_indicatives(
                    organisation_id, acquired, provider.code)
                session.commit()
                if count:
                    logger.info("P1 indicative exchange rates refreshed for organization %s: %d", organisation_id, count)
            except Exception:
                session.rollback()
                logger.warning("P1 indicative exchange rate refresh failed; persisted rates remain available", exc_info=True)
    except Exception:
        session.rollback()
        logger.warning("P1 indicative exchange rate scheduler could not inspect configured organizations", exc_info=True)
    finally:
        session.close()


async def _actualiser_taux_quotidien():
    """Refresh indicative pairs opportunistically; failures never stop the API."""
    while True:
        await asyncio.to_thread(_refresh_indicative_rates_once)
        await asyncio.sleep(24 * 60 * 60)


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        task = None
        if (os.getenv("NEOSYS_FX_SCHEDULER_ENABLED", "false").lower() == "true"
                and os.getenv("NEOSYS_FX_PROVIDER_ENABLED", "false").lower() == "true"):
            task = asyncio.create_task(_actualiser_taux_quotidien())
        try:
            yield
        finally:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="NeoSys Pharma",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(router, dependencies=[Depends(require_access)])
    app.include_router(equipement_router, dependencies=[Depends(require_access)])
    app.include_router(securite_router, dependencies=[Depends(require_access)])
    app.include_router(auth_router)
    app.include_router(catalogue_router)
    app.include_router(stock_api.router)
    app.include_router(vente_api.router)
    app.include_router(proforma_api.router)
    app.include_router(caisse_api.router)
    app.include_router(encaissement_groupe_api.router)
    app.include_router(regularisation_api.router)
    app.include_router(client_api.router)
    app.include_router(tiers_payants_api.router)
    app.include_router(creance_api.router)
    app.include_router(facturation_organisme_api.router)
    app.include_router(promotions_api.router)
    app.include_router(package_composition_api.router)
    app.include_router(fournisseurs_api.router)
    app.include_router(reapprovisionnement_api.router)
    app.include_router(commandes_fournisseur_api.router)
    app.include_router(receptions_api.router)
    app.include_router(retours_fournisseur_api.router)
    app.include_router(factures_fournisseur_api.router)
    app.include_router(approvisionnement_fournisseur_api.router)
    app.include_router(import_dossier_api.router)
    app.include_router(import_expedition_api.router)
    app.include_router(import_paiement_api.router)
    app.include_router(import_frais_api.router)
    app.include_router(monnaie_router, dependencies=[Depends(require_access)])
    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Never echo password input in validation responses.
        errors=[{"loc":e["loc"],"msg":e["msg"],"type":e["type"]} for e in exc.errors()]
        return JSONResponse(status_code=422,content={"detail":errors})

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        response.headers["Referrer-Policy"]="same-origin"
        return response

    web = Path(__file__).parent / "web"
    app.mount("/static", StaticFiles(directory=web), name="static")

    @app.get("/", include_in_schema=False)
    def organisation_interface():
        return FileResponse(web / "index.html")

    @app.get("/health")
    def health_check() -> dict[str, str]:
        return {
            "status": "ok",
            "application": "NeoSys Pharma",
        }

    return app


app = create_app()
