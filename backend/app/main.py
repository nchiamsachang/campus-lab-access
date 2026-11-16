from fastapi import FastAPI

app = FastAPI(title="Campus Lab Access")


@app.get("/health")
def health():
    # confirms only that the app is running
    return {"status": "ok"}
