"""Local-only application entry point for the first development slice."""
from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

app = FastAPI(title="NewsRS", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "newsrs-backend"}
