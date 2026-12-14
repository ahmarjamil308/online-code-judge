from .database import Base, engine
from . import models  # noqa: F401

def run_migrations():
    Base.metadata.create_all(bind=engine)
    print("Database migrations completed successfully.")

if __name__ == "__main__":
    run_migrations()
