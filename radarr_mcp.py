from fastmcp import FastMCP
from fastmcp_docs import FastMCPDocs
import requests
from log import setup_global_logging
import logging
from os import getenv
from dotenv import load_dotenv

setup_global_logging()
logger = logging.getLogger("radarr_mcp")

import asyncio

load_dotenv()
RADARR_URL=getenv("RADARR_URL")
RADARR_API_KEY=getenv("RADARR_API")

mcp = FastMCP("Radarr MCP", instructions="Radarr Application MCP to ask Radarr to fetch movies and download them etc")

@mcp.tool
def multiply(a: float, b: float) -> float:
    """Multiplies two numbers together."""
    return a * b

@mcp.tool
def divide(a:float, b:float) -> float:
    """Divides a number by the other"""
    return a/b

@mcp.tool
def check_radarr():
    """Checks if radarr is working. if fail on first try, dont try again"""
    logger.info(f"Requesting Radarr for status check")
    header = {"X-Api-Key": RADARR_API_KEY}
    try:
        response = requests.get(f"{RADARR_URL}/api/v3/system/status", headers=header, timeout=5)
        logger.info(f"Response status code: {response.status_code}")
        
        if response.status_code == 200:
            return "Radarr is online and operational."
        else:
            return f"Radarr returned HTTP error {response.status_code}"
    except Exception as e:
        logger.error(f"Request Failure in Radarr_Check: {e}")
        return f"Failed to connect to Radarr: {e}"



docs = FastMCPDocs(mcp, title="My MCP Tools")
asyncio.run(docs.setup())

if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=8000)