import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Post, User
from app.routes import approvals, posts as post_routes
from app.services import posts as post_service


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def make_post(db_session):
    user = User(email="approval-test@example.com", password_hash="test")
    db_session.add(user)
    db_session.commit()
    post = Post(user_id=user.id, status="pending_approval", approval_token="old-review-token", content={"x": "old copy"})
    db_session.add(post)
    db_session.commit()
    return user, post


def test_request_changes_revokes_old_approval_link(db_session, monkeypatch):
    monkeypatch.setattr(post_service, "run_generation", lambda *args, **kwargs: None)
    _, post = make_post(db_session)

    post_service.request_changes(db_session, post, "Rewrite the opening.")

    assert post.status == "changes_requested"
    assert post.approval_token is None
    with pytest.raises(HTTPException) as exc:
        approvals._by_token(db_session, "old-review-token")
    assert exc.value.status_code == 404


def test_manual_regeneration_revokes_old_approval_link(db_session, monkeypatch):
    monkeypatch.setattr(post_routes, "run_generation", lambda *args, **kwargs: None)
    user, post = make_post(db_session)

    response = post_routes.regenerate(post.id, body={}, uid=user.id, db=db_session)

    assert response["post"]["approval_token"] is None
    with pytest.raises(HTTPException) as exc:
        approvals._by_token(db_session, "old-review-token")
    assert exc.value.status_code == 404


def test_post_cannot_be_approved_while_changes_are_requested(db_session):
    _, post = make_post(db_session)
    post.status = "changes_requested"

    with pytest.raises(HTTPException) as exc:
        post_service.approve_post(db_session, post)
    assert exc.value.status_code == 409
