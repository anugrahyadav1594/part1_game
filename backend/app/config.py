import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")
SESSION_TTL_HOURS = int(os.getenv("SESSION_TTL_HOURS", "12"))
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
ADMIN_NAME = os.getenv("ADMIN_NAME", "Administrator")
COMPETITION_NAME = os.getenv("COMPETITION_NAME", "News-Based Trading Competition")
STATIC_DIR = os.getenv("STATIC_DIR", "")
TX_TTL_SECONDS = 30
