from fastapi import FastAPI

app = FastAPI(title="reviewpilot API")


@app.get("/health")
def health():
    return {"status": "ok"}
