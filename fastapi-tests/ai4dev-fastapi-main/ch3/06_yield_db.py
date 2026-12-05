from typing import Annotated

from fastapi import FastAPI, Depends

app = FastAPI()

class FakeSession:
    def query(self, model):
        return self
    def all(self):
        return [{"id": 1, "name": "Laptop"},{"id": 2, "name": "Mouse"}]
    def close(self):
        print("Session Closed")

def get_db():
    db = FakeSession()
    try:
        yield db
    finally:
        db.close()

DbDep = Annotated[FakeSession, Depends(get_db)]

@app.get("/items/")
async def read_items(db: DbDep):
    return db.query(None).all()

@app.get("/crash/")
async def crash(db: DbDep):
    raise ValueError("Something went wrong")