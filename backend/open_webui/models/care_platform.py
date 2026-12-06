"""Explicit platform grants, separate from native technical administrator role."""
from sqlalchemy import BigInteger, Boolean, Column, Integer, JSON, Text, ForeignKey
from open_webui.internal.db import Base


class PlatformAccess(Base):
    __tablename__='care_platform_access'
    user_id=Column(Text,ForeignKey('user.id',ondelete='CASCADE'),primary_key=True)
    is_admin=Column(Boolean,nullable=False,default=False)
    disabled=Column(Boolean,nullable=False,default=False)


class PlatformState(Base):
    __tablename__='care_platform_state'
    id=Column(Text,primary_key=True)
    revision=Column(Integer,nullable=False,default=1)


class PlatformEvent(Base):
    __tablename__='care_platform_event'
    id=Column(Text,primary_key=True)
    actor_id=Column(Text,nullable=False)
    action=Column(Text,nullable=False)
    target_id=Column(Text,nullable=False)
    revision=Column(Integer,nullable=False)
    details=Column(JSON,nullable=False)
    created_at=Column(BigInteger,nullable=False)
