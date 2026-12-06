"""Platform-owned phone identities, professional applications and one-use SMS proofs."""
from sqlalchemy import BigInteger, Column, ForeignKey, Integer, Text
from open_webui.internal.db import Base


class CarePhoneIdentity(Base):
    __tablename__='care_phone_identity'
    mobile_hash=Column(Text,primary_key=True)
    user_id=Column(Text,ForeignKey('user.id',ondelete='CASCADE'),nullable=False,unique=True)
    mobile_last4=Column(Text,nullable=False)
    status=Column(Text,nullable=False,default='active')
    provenance=Column(Text,nullable=False)
    created_at=Column(BigInteger,nullable=False)
    updated_at=Column(BigInteger,nullable=False)


class CarePhoneApplication(Base):
    __tablename__='care_phone_application'
    mobile_hash=Column(Text,ForeignKey('care_phone_identity.mobile_hash',ondelete='CASCADE'),primary_key=True)
    user_id=Column(Text,ForeignKey('user.id',ondelete='CASCADE'),nullable=False,unique=True)
    name=Column(Text,nullable=False)
    organization=Column(Text,nullable=False)
    department=Column(Text,nullable=False)
    status=Column(Text,nullable=False)
    decision_note=Column(Text,nullable=False,default='')
    revision=Column(Integer,nullable=False,default=1)
    created_at=Column(BigInteger,nullable=False)
    updated_at=Column(BigInteger,nullable=False)


class CarePhoneProof(Base):
    __tablename__='care_phone_proof'
    token_hash=Column(Text,primary_key=True)
    mobile_hash=Column(Text,nullable=False,index=True)
    application_revision=Column(Integer,nullable=False)
    expires_at=Column(BigInteger,nullable=False,index=True)
    consumed_at=Column(BigInteger,nullable=True)
