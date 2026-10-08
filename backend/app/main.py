from fastapi import FastAPI

from app.github.routes import router as github_router

app = FastAPI(title="reviewpilot API")
app.include_router(github_router)


@app.get("/health")
def health():
    return {"status": "ok"}
