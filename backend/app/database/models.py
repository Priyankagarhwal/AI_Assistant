from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database.database import Base


def _utcnow():
    return datetime.now(timezone.utc)


class Workspace(Base):
    __tablename__ = "workspaces"

    workspace_id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String)
    created_at = Column(DateTime, default=_utcnow)

    documents = relationship(
        "Document", back_populates="workspace", cascade="all, delete-orphan"
    )
    conversations = relationship(
        "Conversation", back_populates="workspace", cascade="all, delete-orphan"
    )


class Document(Base):
    __tablename__ = "documents"

    document_id = Column(String, primary_key=True, index=True)
    workspace_id = Column(
        String,
        ForeignKey("workspaces.workspace_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename = Column(String, nullable=False)  # original name shown in the UI
    file_path = Column(String, nullable=False)  # stored as <document_id>.pdf on disk
    uploaded_at = Column(DateTime, default=_utcnow)

    workspace = relationship("Workspace", back_populates="documents")


class Conversation(Base):
    """A chat thread (like a ChatGPT conversation) inside one workspace."""

    __tablename__ = "conversations"

    conversation_id = Column(String, primary_key=True, index=True)
    workspace_id = Column(
        String,
        ForeignKey("workspaces.workspace_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = Column(String, nullable=False, default="New chat")
    # Long-term memory: rolling LLM summary of turns older than the recent window.
    memory_summary = Column(Text, nullable=False, default="")
    summarized_turns = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    workspace = relationship("Workspace", back_populates="conversations")
    messages = relationship(
        "Message",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
    )


class Message(Base):
    __tablename__ = "messages"

    message_id = Column(String, primary_key=True, index=True)
    conversation_id = Column(
        String,
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role = Column(String, nullable=False)  # "user" | "assistant"
    content = Column(Text, nullable=False)
    # Assistant-only fields
    standalone_question = Column(Text)
    sources_json = Column(Text, default="[]")
    grounded = Column(Boolean, default=True)
    cached = Column(Boolean, default=False)
    latency_ms = Column(Float)
    timings_json = Column(Text, default="{}")
    feedback = Column(Integer)  # +1 / -1 / NULL
    feedback_comment = Column(Text)
    created_at = Column(DateTime, default=_utcnow)

    conversation = relationship("Conversation", back_populates="messages")
