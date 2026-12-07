from fastapi import APIRouter

from app.api.v1 import (
    ai,
    analyst,
    auth,
    datasets,
    domains,
    explore,
    gold_models,
    health,
    imports,
    ingestion,
    ml,
    notifications,
    pipelines,
    quality,
    runs,
    sources,
    sql,
    streaming,
    users,
    warehouse,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(imports.router)
api_router.include_router(datasets.router)
api_router.include_router(domains.router)
api_router.include_router(explore.router)
api_router.include_router(gold_models.router)
api_router.include_router(pipelines.router)
api_router.include_router(runs.router)
api_router.include_router(quality.router)
api_router.include_router(sources.router)
api_router.include_router(ingestion.router)
api_router.include_router(streaming.router)
api_router.include_router(sql.router)
api_router.include_router(ml.router)
api_router.include_router(ai.router)
api_router.include_router(notifications.router)
api_router.include_router(analyst.router)
api_router.include_router(warehouse.router)
