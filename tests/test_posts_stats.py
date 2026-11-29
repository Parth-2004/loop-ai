from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Post, User
from app.routes.posts import stats


def test_dashboard_pipeline_prioritizes_scheduled_posts():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    try:
        with Session() as db:
            user = User(email="pipeline@example.com", password_hash="test")
            db.add(user)
            db.commit()

            now = datetime.now(timezone.utc)
            later = Post(user_id=user.id, status="pending_approval", topic="Later", scheduled_for=now + timedelta(days=2), platforms=[])
            sooner = Post(user_id=user.id, status="pending_approval", topic="Sooner", scheduled_for=now + timedelta(days=1), platforms=[])
            unscheduled = [
                Post(user_id=user.id, status="pending_approval", topic=f"Unscheduled {i}", platforms=[])
                for i in range(9)
            ]
            db.add_all([later, sooner, *unscheduled])
            db.commit()

            result = stats(uid=user.id, db=db)["upcoming"]

            assert [item["id"] for item in result[:2]] == [sooner.id, later.id]
            assert len(result) == 8
            assert all(item["scheduled_for"] is None for item in result[2:])
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
