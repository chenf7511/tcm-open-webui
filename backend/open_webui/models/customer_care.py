from sqlalchemy import JSON, BigInteger, Column, ForeignKey, Integer, Text, UniqueConstraint

from open_webui.internal.db import Base


class CareState(Base):
    __tablename__ = 'customer_care_state'
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), primary_key=True)
    intake = Column(JSON, nullable=False, default=dict)
    revision = Column(Integer, nullable=False, default=1)
    active_plan_id = Column(Text, nullable=True)


class CareDocument(Base):
    __tablename__ = 'customer_care_document'
    id = Column(Text, primary_key=True)
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), nullable=False)
    kind = Column(Text, nullable=False)
    input_digest = Column(Text, nullable=False)
    source = Column(JSON, nullable=False)
    status = Column(Text, nullable=False)
    body = Column(Text, nullable=False, default='')
    adopted_body = Column(Text, nullable=True)
    adopted_at = Column(BigInteger, nullable=True)
    adopted_by = Column(Text, nullable=True)
    adopted_by_user_id = Column(Text, nullable=True)
    author_id = Column(Text, nullable=False)
    author_name = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint('resident_id', 'kind', 'input_digest', name='uq_customer_care_document_input'),
    )


class CareTask(Base):
    __tablename__ = 'customer_care_task'
    id = Column(Text, primary_key=True)
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), nullable=False)
    plan_id = Column(Text, ForeignKey('customer_care_document.id'), nullable=False)
    question = Column(Text, nullable=False)
    due_at = Column(BigInteger, nullable=False)
    status = Column(Text, nullable=False, default='pending')
    announced_at = Column(BigInteger, nullable=True)
    revision = Column(Integer, nullable=False, default=1)
    response = Column(JSON, nullable=True)
    author_id = Column(Text, nullable=False)
    author_name = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
