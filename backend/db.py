import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import declarative_base, sessionmaker

root = Path(os.getenv("STORAGE_ROOT", Path(__file__).parent / "data")).resolve()
root.mkdir(parents=True, exist_ok=True)
engine = create_engine(
    os.getenv("DATABASE_URL", f"sqlite:///{root / 'catalog.db'}"), pool_pre_ping=True
)
if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def enforce_fk(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(engine, expire_on_commit=False)
Base = declarative_base()


def uid():
    return uuid4().hex


class Source(Base):
    __tablename__ = "sources"
    id = Column(String, primary_key=True, default=uid)
    publication = Column(String, nullable=False)
    edition = Column(String, nullable=False)
    issued = Column(String, nullable=False)
    status = Column(String, nullable=False, default="reserved")
    checksum = Column(String)
    count = Column(Integer, default=0)
    expires = Column(Float, nullable=False)
    error = Column(String)


class Page(Base):
    __tablename__ = "pages"
    source = Column(String, ForeignKey("sources.id"), primary_key=True)
    position = Column(Integer, primary_key=True)
    width = Column(Integer, nullable=False)
    height = Column(Integer, nullable=False)
    checksum = Column(String, nullable=False)


class Story(Base):
    __tablename__ = "stories"
    id = Column(String, primary_key=True, default=uid)
    source = Column(String, ForeignKey("sources.id"), nullable=False)
    headline = Column(String, nullable=False)
    category = Column(String, nullable=False)
    __table_args__ = (UniqueConstraint("source", "id"),)


class Extraction(Base):
    __tablename__ = "extractions"
    source = Column(String, primary_key=True)
    page = Column(Integer, primary_key=True)
    state = Column(String, nullable=False)
    updated = Column(Float, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["source", "page"], ["pages.source", "pages.position"]),
    )


class Review(Base):
    __tablename__ = "reviews"
    story = Column(String, ForeignKey("stories.id"), primary_key=True)
    status = Column(String, nullable=False, default="pending")
    version = Column(Integer, nullable=False, default=1)
    body = Column(String, nullable=False, default="")
    prediction = Column(JSON)
    history = Column(JSON, nullable=False, default=list)
    __mapper_args__ = {"version_id_col": version}


class Region(Base):
    __tablename__ = "regions"
    story = Column(String, primary_key=True)
    sequence = Column(Integer, primary_key=True)
    source = Column(String, nullable=False)
    page = Column(Integer, nullable=False)
    x = Column(Float, nullable=False)
    y = Column(Float, nullable=False)
    w = Column(Float, nullable=False)
    h = Column(Float, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["source", "story"], ["stories.source", "stories.id"]),
        ForeignKeyConstraint(["source", "page"], ["pages.source", "pages.position"]),
        CheckConstraint("x>=0 AND y>=0 AND w>0 AND h>0 AND x+w<=1 AND y+h<=1"),
    )
