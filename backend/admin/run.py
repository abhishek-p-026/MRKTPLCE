import sys
import os
import uvicorn

# Ensure app package is in python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.core.logging import setup_logging  # noqa: E402

if __name__ == "__main__":
    setup_logging()
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_config=None,  # keep the centralized setup_logging() config
    )
