from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from contextlib import asynccontextmanager
from database.connection import init_db
from config import settings
from api.routes import router as api_router
from api.dependencies.rate_limiter import limiter
from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler
import asyncio
import sys
from typing import List
from services.price_monitor import monitor_prices_loop
from services.visit_monitor import monitor_visits_loop

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup actions
    print("Starting up Griha AI Backend...")
    await init_db()
    
    # Start background price monitor
    price_monitor_task = asyncio.create_task(monitor_prices_loop())
    visit_monitor_task = asyncio.create_task(monitor_visits_loop())
    
    yield
    
    # Shutdown actions
    print("Shutting down Griha AI Backend...")
    price_monitor_task.cancel()
    visit_monitor_task.cancel()

app = FastAPI(
    title="Griha AI API",
    description="Backend API for Griha AI property platform",
    version="1.0.0",
    lifespan=lifespan
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


def _build_cors_origins() -> List[str]:
    origins = [settings.frontend_url]

    origins.append("http://localhost:3000")
    origins.append("http://127.0.0.1:3000")

    return list(dict.fromkeys(origin.rstrip("/") for origin in origins if origin))


# Listing responses are large JSON and compress well.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# CORS framework for frontend connectivity
app.add_middleware(
    CORSMiddleware,
    allow_origins=_build_cors_origins(),
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# HEAD is what many uptime monitors send.
@app.api_route("/health", methods=["GET", "HEAD"])
async def health_check():
    """Render and generic health check endpoint."""
    return {"status": "ok", "app_env": settings.app_env}

app.include_router(api_router)
