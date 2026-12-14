import os
import redis
import docker
from fastapi import FastAPI
from sqlalchemy import create_engine, text

app = FastAPI(title="Online Code Judge Platform")

DATABASE_URL = os.getenv("DATABASE_URL")
REDIS_URL = os.getenv("REDIS_URL")

@app.get("/")
def root():
    return {"message": "Online Code Judge API is running"}

@app.get("/health")
def health_check():
    status = {"database": "down", "queue": "down", "runner": "down"}
    
    # 1. Check Database
    try:
        engine = create_engine(DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        status["database"] = "healthy"
    except Exception as e:
        status["database"] = f"error: {str(e)}"

    # 2. Check Redis Queue
    try:
        r = redis.from_url(REDIS_URL)
        if r.ping():
            status["queue"] = "healthy"
    except Exception as e:
        status["queue"] = f"error: {str(e)}"

    # 3. Check Docker Sandbox Runner
    try:
        client = docker.from_env()
        client.ping()
        status["runner"] = "healthy"
    except Exception as e:
        status["runner"] = f"error: {str(e)}"

    overall = "healthy" if all(v == "healthy" for v in status.values()) else "degraded"
    return {"status": overall, "components": status}
