"""
FastAPI Integration

python ch5/02_create_table.py
"""

import os
from decimal import Decimal
from datetime import datetime
from typing import Annotated

from dotenv import load_dotenv
from fastapi import FastAPI, Depends
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import create_engine, String, Numeric, func, DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

engine=create_engine(DATABASE_URL)

SessionLocal = sessionmaker(bind=engine)

class Base(DeclarativeBase):
    pass

class Item(Base):
    __tablename__ = "item"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    description: Mapped[str | None] = mapped_column(String(500))
    price: Mapped[Decimal] = mapped_column(Numeric(10,2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

Base.metadata.create_all(engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

SessionDep = Annotated[Session, Depends(get_db)]

class ItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, min_length=1, max_length=500)
    price: Decimal = Field(gt=0, max_digits=10, decimal_places=2)

class ItemOut(ItemCreate):
    id: int
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

app = FastAPI()

@app.post("/items", response_model=ItemOut, status_code=201)
def create_item(item: ItemCreate, db:SessionDep):
    with db.begin():
        db_item = Item(**item.model_dump())
        db.add(db_item)
        return db_item




