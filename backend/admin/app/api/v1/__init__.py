from fastapi import APIRouter
from app.api.v1.auth import router as auth_router
from app.api.v1.users import router as users_router
from app.api.v1.tools import router as tools_router
from app.api.v1.mcps import router as mcps_router
from app.api.v1.third_party import router as third_party_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.credentials import router as credentials_router
from app.api.v1.client_gateway import router as client_gateway_router
from app.api.v1.providers import router as providers_router
from app.api.v1.presets import router as presets_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(tools_router)
api_router.include_router(mcps_router)
api_router.include_router(third_party_router)
api_router.include_router(dashboard_router)
api_router.include_router(credentials_router)
api_router.include_router(client_gateway_router)
api_router.include_router(providers_router)
api_router.include_router(presets_router)
