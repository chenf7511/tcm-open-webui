from sqlalchemy import BigInteger, Column, ForeignKey, Integer, JSON, Text, UniqueConstraint
from open_webui.internal.db import Base


class CareLegacyIdentity(Base):
    __tablename__ = 'care_legacy_identity'
    id = Column(Text, primary_key=True)
    namespace = Column(Text, nullable=False)
    source_user_id = Column(Text, nullable=False)
    source_principal_id = Column(Text, nullable=False)
    user_id = Column(Text, ForeignKey('user.id'), nullable=False, index=True)
    source_status = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint('namespace', 'source_user_id'),)


class CareLegacyArchive(Base):
    __tablename__ = 'care_legacy_archive'
    id = Column(Text, primary_key=True)
    namespace = Column(Text, nullable=False)
    source_case_id = Column(Text, nullable=False)
    hospital_id = Column(Text, nullable=False, index=True)
    resident_id = Column(Text, ForeignKey('hospital_resident.id'), nullable=False, index=True)
    source_revision = Column(Integer, nullable=False)
    source_digest = Column(Text, nullable=False)
    sections = Column(JSON, nullable=False)
    imported_at = Column(BigInteger, nullable=False)
    source_updated_at = Column(Text, nullable=False)
    __table_args__ = (UniqueConstraint('namespace', 'source_case_id'),)


class CareLegacyRevision(Base):
    __tablename__ = 'care_legacy_revision'
    id = Column(Text, primary_key=True)
    archive_id = Column(Text, ForeignKey('care_legacy_archive.id'), nullable=False, index=True)
    source_revision = Column(Integer, nullable=False)
    source_digest = Column(Text, nullable=False)
    raw_file = Column(Text, nullable=False)
    imported_at = Column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint('archive_id', 'source_digest'),)
