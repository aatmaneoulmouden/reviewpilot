from fastapi import FastAPI

from app.governance.routes import router as governance_router
from app.github.routes import router as github_router
from app.notifications.routes import router as notifications_router
from app.repositories.routes import router as repositories_router
from app.reviews.routes import router as reviews_router
from app.webhooks.routes import router as webhooks_router

app = FastAPI(title="reviewpilot API")
app.include_router(github_router)
app.include_router(repositories_router)
app.include_router(webhooks_router)
app.include_router(reviews_router)
app.include_router(governance_router)
app.include_router(notifications_router)


@app.get("/health")
def health():
    return {"status": "ok"}
