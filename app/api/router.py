from fastapi import APIRouter
from app.api.endpoints import scrape, health

api_router = APIRouter()
api_router.include_router(scrape.router, tags=["Scraping"])
api_router.include_router(health.router, tags=["Health"])
