"""Durable per-archive request ordering. Queue payloads stay in private DB storage."""
from sqlalchemy import BigInteger, Column, ForeignKey, Integer, JSON, Text
from open_webui.internal.db import Base


class CareChatRequest(Base):
    __tablename__ = 'care_chat_request'
    sequence = Column(Integer, primary_key=True, autoincrement=True)
    id = Column(Text, nullable=False, unique=True)
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), nullable=False, index=True)
    hospital_id = Column(Text, nullable=False, index=True)
    actor_id = Column(Text, nullable=False)
    actor_name = Column(Text, nullable=False)
    session_stamp = Column(Text, nullable=True)
    kind = Column(Text, nullable=False)
    payload = Column(JSON, nullable=False)
    input_digest = Column(Text, nullable=False)
    status = Column(Text, nullable=False, index=True)
    fence = Column(Integer, nullable=False, default=0)
    owner_process = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class CareChatLane(Base):
    __tablename__ = 'care_chat_lane'
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), primary_key=True)
    active_request_id = Column(Text, nullable=True)
    fence = Column(Integer, nullable=False, default=0)
    heartbeat = Column(BigInteger, nullable=False, default=0)
