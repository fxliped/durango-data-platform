from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from durango.api import extractions, uploads, users, workspaces
from durango.api.deps import DbSession
from durango.config import get_app_settings
from durango.db.database import engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    engine.dispose()


app = FastAPI(title="Durango API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_app_settings().cors_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)
app.include_router(users.router)
app.include_router(workspaces.router)
app.include_router(uploads.router)
app.include_router(extractions.router)


@app.get("/health")
def health(db: DbSession) -> dict[str, str]:
    """Public: used by load balancers and CI, so no sign-in needed."""
    db.execute(text("SELECT 1"))
    return {"status": "ok"}
