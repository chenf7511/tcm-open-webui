from sqlalchemy import JSON, BigInteger, Column, Integer, Text

from open_webui.internal.db import Base


class PurgeReceipt(Base):
    __tablename__ = 'customer_purge_receipt'
    id = Column(Text, primary_key=True)
    group_id = Column(Text, nullable=False)
    actor_id = Column(Text, nullable=False)
    actor_name = Column(Text, nullable=False)
    binding = Column(Text, nullable=False)
    record_ids = Column(JSON, nullable=False)
    created_at = Column(BigInteger, nullable=False)


class PurgeFileJob(Base):
    __tablename__ = 'customer_purge_file_job'
    id = Column(Text, primary_key=True)
    request_id = Column(Text, nullable=False)
    path = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(BigInteger, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
