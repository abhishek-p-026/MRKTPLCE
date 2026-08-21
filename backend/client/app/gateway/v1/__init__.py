"""Aggregates the client gateway v1 routers into a single ``api_router``."""
from fastapi import APIRouter

from app.gateway.v1.auth import router as auth_router
from app.gateway.v1.chat import router as chat_router
from app.gateway.v1.mcps import router as mcps_router
from app.gateway.v1.services import router as services_router
from app.gateway.v1.tools import router as tools_router
from app.gateway.v1.whatsapp import router as whatsapp_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(services_router)
api_router.include_router(mcps_router)
api_router.include_router(whatsapp_router)
api_router.include_router(tools_router)
api_router.include_router(chat_router)