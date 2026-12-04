"""Explicit, hospital-scoped asynchronous expert review. No model inference."""
from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Integer, JSON, Text, UniqueConstraint
from open_webui.internal.db import Base


class CareExpertTarget(Base):
    __tablename__ = 'care_expert_target'
    id = Column(Text, primary_key=True)
    hospital_id = Column(Text, ForeignKey('care_hospital_workspace.id'), nullable=False, index=True)
    user_id = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    aliases = Column(JSON, nullable=False, default=list)
    active = Column(Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint('hospital_id', 'user_id'),)


class CareExpertRequest(Base):
    __tablename__ = 'care_expert_request'
    id = Column(Text, primary_key=True)
    hospital_id = Column(Text, nullable=False, index=True)
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), nullable=False, index=True)
    target_id = Column(Text, nullable=False)
    reviewer_id = Column(Text, nullable=False, index=True)
    requester_id = Column(Text, nullable=False)
    requester_name = Column(Text, nullable=False)
    question = Column(Text, nullable=False)
    snapshot = Column(JSON, nullable=False)
    snapshot_digest = Column(Text, nullable=False)
    status = Column(Text, nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    delivered_version = Column(Integer, nullable=False, default=0)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class CareExpertVersion(Base):
    __tablename__ = 'care_expert_version'
    id = Column(Text, primary_key=True)
    request_id = Column(Text, ForeignKey('care_expert_request.id'), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    body = Column(Text, nullable=False)
    body_digest = Column(Text, nullable=False)
    author_id = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    confirmed_at = Column(BigInteger, nullable=True)
    delivered_at = Column(BigInteger, nullable=True)
    delivery_request_id = Column(Text, nullable=True)
    comparison = Column(Text, nullable=False, default='pending')
    compared_by = Column(Text, nullable=True)
    clinical_use = Column(Text, nullable=False, default='unreviewed')
    clinical_note = Column(Text, nullable=False, default='')
    clinical_actor = Column(Text, nullable=True)
    __table_args__ = (UniqueConstraint('request_id', 'version'),)


class CareOAuthRecord(Base):
    __tablename__ = 'care_expert_oauth'
    id = Column(Text, primary_key=True)
    kind = Column(Text, nullable=False, index=True)
    document = Column(JSON, nullable=False)
