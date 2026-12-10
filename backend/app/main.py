from fastapi import FastAPI

app = FastAPI(
    title="Warehouse Manager Copilot API",
    version ="0.1.0"
)

@app.get("/api/health")
def health_check():
    """
    Confirm that the API process is running.
    """

    return {"status":"ok"}
