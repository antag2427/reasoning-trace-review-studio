import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import User
from app.security import hash_password, make_session


@pytest.fixture()
def test_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = TestingSession()
    try:
        yield db
    finally:
        db.close(); engine.dispose()


@pytest.fixture()
def client(test_db):
    def override_db():
        yield test_db
    app.dependency_overrides[get_db] = override_db
    user = User(username="admin", password_hash=hash_password("Correct-Horse-Battery-7!"), role="admin", export_label="Admin", account_type="local_account", is_active=True)
    test_db.add(user); test_db.commit()
    with TestClient(app) as test_client:
        test_client.cookies.set("rtrs_session", make_session(user.id, user.session_version))
        test_client.cookies.set("rtrs_csrf", "test-csrf-token")
        test_client.headers.update({"X-CSRF-Token": "test-csrf-token"})
        yield test_client
    app.dependency_overrides.clear()
