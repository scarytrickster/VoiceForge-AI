"""Exercise the initial migration in a disposable, in-memory database."""

from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Agent, Conversation, Message


def test_postgresql_update_timestamps() -> None:
    for statement in (
        update(Agent).values(is_active=False),
        update(Conversation).values(status="closed"),
    ):
        sql = str(statement.compile(dialect=postgresql.dialect()))
        assert "updated_at=statement_timestamp()" in sql
        assert "created_at" not in sql
    for model in (Agent, Conversation, Message):
        assert model.__table__.c.created_at.type.timezone
    assert "updated_at" not in Message.__table__.c


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    revision = scripts.get_revision("38d22c744d42")
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.upgrade()
        with Session(connection) as db:
            yield db
    engine.dispose()


def test_relationships_and_defaults(session: Session) -> None:
    agent = Agent(name="Demo", system_prompt="Answer briefly")
    conversation = Conversation(agent=agent, channel="chat")
    message = Message(conversation=conversation, role="user", content="Hello")
    session.add(agent)
    session.flush()
    session.expire_all()

    assert all(isinstance(row.id, UUID) for row in (agent, conversation, message))
    assert agent.is_active and conversation.status == "open"
    assert agent.conversations == [conversation]
    assert conversation.agent is agent and conversation.agent_id == agent.id
    assert conversation.messages == [message]
    assert message.conversation is conversation and message.conversation_id == conversation.id
    assert message.created_at and agent.updated_at and conversation.updated_at

    schema = inspect(session.get_bind())
    for table in ("agents", "conversations", "messages"):
        assert all(not column["nullable"] for column in schema.get_columns(table))


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("name", "  ", "ck_agents_name"),
        ("channel", "email", "ck_conversations_channel"),
        ("status", "pending", "ck_conversations_status"),
        ("role", "admin", "ck_messages_role"),
        ("content", None, "NOT NULL"),
        ("agent_id", uuid4(), "FOREIGN KEY"),
        ("conversation_id", uuid4(), "FOREIGN KEY"),
    ],
)
def test_database_rejects_invalid_values(session: Session, field, value, constraint) -> None:
    agent = Agent(name="Demo", system_prompt="Answer briefly")
    conversation = Conversation(agent=agent, channel="chat")
    message = Message(conversation=conversation, role="user", content="Hello")
    session.add(agent)
    session.flush()
    row = next(obj for obj in (agent, conversation, message) if hasattr(obj, field))
    table = row.__table__
    values = {c.name: getattr(row, c.name) for c in table.columns}
    values.update(id=uuid4(), **{field: value})
    with pytest.raises(IntegrityError, match=constraint):
        session.execute(table.insert().values(values))
