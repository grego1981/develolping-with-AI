from fastapi import FastAPI

app = FastAPI(title="AI CHAT API", version="1.0")


@app.get("/health")
def health():
    return {"status": "ok"}