import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Add project root to sys.path so backend modules can be imported
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from backend.app.config import APP_NAME, APP_VERSION
from backend.app.api.routes import router as api_router
from backend.app.api.websocket import ws_router
from backend.app.api.broadcast import router as broadcast_router
from backend.app.aapda_mitra.router import router as aapda_mitra_router
from backend.app.core.ml_engine import ml_engine

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Multi-Source Flash Flood Early Warning & Decision Support System for Hilly Regions"
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(api_router)
app.include_router(ws_router)
app.include_router(broadcast_router)
app.include_router(aapda_mitra_router)

# Intelligent Dual-Engine Frontend Serving (React TSX Build with Seamless Vanilla Fallback)
FRONTEND_REACT_DIST = PROJECT_ROOT / "frontend_react" / "dist"
FRONTEND_DIR = PROJECT_ROOT / "frontend"

if FRONTEND_REACT_DIST.exists() and (FRONTEND_REACT_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_REACT_DIST / "assets")), name="react-assets")

# 👇 ADD THIS BLOCK TO SERVE DISASTER PHOTOS PROPERLY
DISASTER_PHOTOS_DIR = PROJECT_ROOT / "frontend_react" / "public" / "disaster_photos"
if DISASTER_PHOTOS_DIR.exists():
    app.mount("/disaster_photos", StaticFiles(directory=str(DISASTER_PHOTOS_DIR)), name="disaster-photos")


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

@app.get("/")
def serve_index():
    # 1. Prefer compiled React + TSX build if available
    react_index = FRONTEND_REACT_DIST / "index.html"
    if react_index.exists():
        return FileResponse(
            str(react_index), 
            headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}
        )

    # 2. Seamlessly fall back to working Vanilla HTML if React build is not present
    vanilla_index = FRONTEND_DIR / "index.html"
    if vanilla_index.exists():
        return FileResponse(
            str(vanilla_index),
            headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}
        )

    return {"message": f"{APP_NAME} Backend Running. Frontend not found."}

@app.on_event("startup")
def startup_event():
    print("=" * 60)
    print(f"🚀 Starting {APP_NAME} v{APP_VERSION}")
    print(f"🧠 Ensuring ML Models are trained & loaded...")
    ml_engine.load_or_train_default()
    print("✅ System initialized and ready!")
    print("=" * 60)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=True)
