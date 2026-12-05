"""
Create table

python ch5/03_crud_operations.py
"""

import os
from decimal import Decimal
from datetime import datetime

from dotenv import load_dotenv
from sqlalchemy import create_engine, String, Numeric, func, DateTime, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

engine=create_engine(DATABASE_URL, echo=True)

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

# CREATE
with Session(engine) as session, session.begin():
    item = Item(
        name="Laptop",
        description="14 inch, 32Gb Ram",
        price=Decimal("1920.99"),
    )

    session.add(item)

    session.flush() # στέλνει INSERT χωρίς commit

    created_id = item.id
    print(f"Created id {created_id}")

input("Press Enter to continue...")

# READ
with Session(engine) as session:
    items = session.scalars(select(Item).order_by(Item.id)).all()
    for i in items:
        print(f"Item: {i.id}: {i.name}, description: {i.description} - price: {i.price}")

input("Press Enter to continue...")

# UPDATE
with Session(engine) as session, session.begin():
    item = session.get(Item, created_id)
    if item:
        item.price = Decimal("999.99")
        print(f"Updated price: {item.price}")
    else:
        print(f"Item {created_id} not found")

input("Press Enter to continue...")

# DELETE
with Session(engine) as session, session.begin():
    item = session.get(Item, created_id)
    if item:
        session.delete(item)
        print(f"Deleted item: {item.id}")
    else:
        print(f"Item {created_id} not found")
