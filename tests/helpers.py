from app.db.database import Base, SessionLocal, engine
from app.security import ratelimit
from app.security.credentials import update_password

PASSWORD = "test-secret-key-is-at-least-thirty-two-chars"


def reset_db(password: str | None = PASSWORD) -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    ratelimit.reset()
    if password:
        with SessionLocal() as db:
            update_password(db, password)
