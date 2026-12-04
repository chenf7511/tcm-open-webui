"""Hospital-scoped configuration and versioned shared knowledge."""
from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Integer, JSON, Text
from open_webui.internal.db import Base


class HospitalWorkspace(Base):
    __tablename__ = 'care_hospital_workspace'
    # The existing group is the hospital boundary; no duplicate membership store.
    id = Column(Text, ForeignKey('group.id'), primary_key=True)
    name = Column(Text, nullable=False)
    owner_id = Column(Text, nullable=False)
    model_id = Column(Text, nullable=False, default='')
    active = Column(Boolean, nullable=False, default=True)
    maintainer_ids = Column(JSON, nullable=False, default=list)
    knowledge_revision = Column(Integer, nullable=False, default=1)
    created_at = Column(BigInteger, nullable=False)


class HospitalKnowledge(Base):
    __tablename__ = 'care_hospital_knowledge'
    id = Column(Text, primary_key=True)
    hospital_id = Column(Text, ForeignKey('care_hospital_workspace.id'), nullable=False, index=True)
    title = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    status = Column(Text, nullable=False, default='candidate')
    revision = Column(Integer, nullable=False, default=1)
    sources = Column(JSON, nullable=False, default=list)
    conditions = Column(Text, nullable=False, default='')
    author_id = Column(Text, nullable=False)
    author_name = Column(Text, nullable=False)
    confirmed_by = Column(Text, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class HospitalKnowledgeVersion(Base):
    __tablename__ = 'care_hospital_knowledge_version'
    id = Column(Text, primary_key=True)
    hospital_id = Column(Text, nullable=False, index=True)
    knowledge_id = Column(Text, nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    document = Column(JSON, nullable=False)
    actor_id = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
