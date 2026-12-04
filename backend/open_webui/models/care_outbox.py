from sqlalchemy import BigInteger, Column, Integer, Text
from open_webui.internal.db import Base


class CareOutbox(Base):
    __tablename__ = 'care_event_outbox'
    id = Column(Text, primary_key=True)
    chat_id = Column(Text, nullable=False, index=True)
    event_type = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    delivered_at = Column(BigInteger, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
