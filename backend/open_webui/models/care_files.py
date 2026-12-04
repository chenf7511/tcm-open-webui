from sqlalchemy import BigInteger, Column, ForeignKey, Text
from open_webui.internal.db import Base


class CareFileOrigin(Base):
    __tablename__ = 'care_file_origin'
    file_id = Column(Text, ForeignKey('file.id', ondelete='CASCADE'), primary_key=True)
    hospital_id = Column(Text, nullable=False, index=True)
    created_by = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
