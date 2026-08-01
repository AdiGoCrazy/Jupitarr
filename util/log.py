import logging
from pathlib import Path

def clear_log_file(log_file_path: str = "app.log"):
    """
    Safely clears/truncates the contents of the specified log file.
    """
    file_path = Path(log_file_path)
    
    if not file_path.exists():
        print(f"Log file '{log_file_path}' does not exist.")
        return

    # Flush all active handlers across all loggers to ensure buffered logs are written first
    for handler in logging.root.handlers:
        handler.flush()

    # Opening in 'w' mode truncates the file to 0 bytes without deleting the file object
    with open(file_path, "w", encoding="utf-8") as f:
        f.truncate(0)

    # Log that the reset occurred
    logger = logging.getLogger(__name__)

def setup_global_logging():
    logging.basicConfig(
        level=logging.DEBUG, # Keeps your app's debug logs
        format="%(asctime)s [%(levelname)s] [%(name)s]: %(message)s",
        handlers=[
            logging.FileHandler("app.log", mode="a", encoding="utf-8"),
        ]
    )

    # Silence the network libraries used by Ollama & LangChain
    # logging.getLogger("").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("mcp.client.streamable_http").setLevel(logging.WARNING)
    logging.getLogger("mcp.server.streamable_http_manager").setLevel(logging.WARNING)
    logging.getLogger("sse_starlette.sse").setLevel(logging.WARNING)
    logging.getLogger("mcp.server.streamable_http").setLevel(logging.WARNING)
    logging.getLogger("mcp.server.lowlevel.server").setLevel(logging.WARNING)
    logging.getLogger("urllib3.connectionpool").setLevel(logging.WARNING)

