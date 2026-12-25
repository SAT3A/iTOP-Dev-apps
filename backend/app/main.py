from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app.auth.routes import router as auth_router
from app.fetch_tickets.routes import router as fetch_tickets_router

app = FastAPI(title="iTop Tickets")
app.include_router(fetch_tickets_router)
app.include_router(auth_router)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/health")
def health():
    return {"status": "ok"}
