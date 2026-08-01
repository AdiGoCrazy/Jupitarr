import logging
from typing import List
from fastmcp import FastMCP
from dotenv import load_dotenv
from os import getenv

# Clean modular imports from your decoupled files
from server.client import RadarrClient
from server.schemas import MovieSummary, MovieSearchResult, ActionResponse
from util.log import setup_global_logging

setup_global_logging()
logger = logging.getLogger("radarr_mcp")

load_dotenv()
RADARR_API = getenv("RADARR_API")
RADARR_URL = getenv("RADARR_URL", "http://localhost:7878")

# Initialize the client without performing blocking startup network calls
client = RadarrClient()

mcp = FastMCP(
    "Radarr MCP", 
    instructions="MCP Server to interface with Radarr for searching, listing, adding, and managing movies."
)

# -------------------------------------------------------------------
# System & Status Tools
# -------------------------------------------------------------------

@mcp.tool
async def check_radarr_status() -> dict:
    """Checks system connectivity and operational status of the Radarr server."""
    status = await client.system_status()
    if status:
        return {"status": "online", "version": status.get("version", "unknown")}
    return {"status": "offline", "error": "Unable to connect to Radarr API"}

# -------------------------------------------------------------------
# Read / Search Tools (Token Efficient)
# -------------------------------------------------------------------

@mcp.tool
async def search_movie(term: str) -> List[MovieSearchResult] | ActionResponse:
    """Search for movies by title/keyword across TMDB and local library.
    Use this FIRST when checking if a specific movie exists or finding new movies to add.
    """
    logger.info(f"Searching Radarr for term: {term}")
    results = await client.lookup_movie_term(term)
    if not results:
        return ActionResponse(success=False,message="No Matching Movie Found",movie_id=0)
    
    # Process and sanitize output to save context tokens
    processed = []
    
    for i in results[:5]:  # Limit to top 5 results
        overview = i.get("overview", "")
        if len(overview) > 200:
            overview = overview[:197] + "..."
            processed.append(
            MovieSearchResult(
                tmdb_id=i.get("tmdbId", 0),
                title=i.get("title", "Unknown"),
                year=i.get("year", 0),
                overview=overview,
                in_library=bool(i.get("id") and i.get("id") > 0), # type: ignore
                has_file=bool(i.get("hasFile", False) or i.get("movieFileId", 0) > 0),
                radarr_id=i.get("id") if i.get("id", 0) > 0 else None
            )
        )

    return processed

@mcp.tool
async def list_library_movies() -> List[MovieSummary]:
    """List all movies currently present in the Radarr library.
    ONLY call this for general library overviews, NOT when searching for a specific movie title.
    """
    logger.info("Fetching entire Radarr library summary")
    raw_movies = await client.get_movies()
    return [
        MovieSummary(
            id=m["id"],
            title=m["title"],
            year=m.get("year", 0),
            monitored=m.get("monitored", False),
            has_file=bool(m.get("hasFile", False) or m.get("movieFileId", 0) > 0)
        )
        for m in raw_movies
    ]

# -------------------------------------------------------------------
# Mutation / Action Tools (Write Operations)
# -------------------------------------------------------------------

@mcp.tool
async def add_movie_by_tmdb(tmdb_id: int) -> ActionResponse:
    """Adds a movie to Radarr using its TMDB ID and triggers an automatic download search."""
    logger.info(f"Adding TMDB ID {tmdb_id} to Radarr")
    res = await client.add_movie(tmdbid=tmdb_id)
    
    if res and "id" in res:
        return ActionResponse(
            success=True,
            message=f"Successfully added '{res.get('title')}' to library and queued search.",
            movie_id=res["id"]
        )
    return ActionResponse(success=False, message=f"Failed to add movie with TMDB ID {tmdb_id}.")

@mcp.tool
async def download_movie_collection(movie_tmdb_id: int) -> ActionResponse:
    """Finds all movies in a franchise/collection given a single movie's TMDB ID and adds missing entries to Radarr."""
    logger.info(f"Finding collection for movie TMDB ID: {movie_tmdb_id}")
    tmdb_list = await client.find_collection_movie_tmdbid(movie_tmdb_id)
    
    if not tmdb_list:
        return ActionResponse(
            success=False, 
            message=f"No collection found containing movie TMDB ID {movie_tmdb_id}."
        )

    results = await client.download_collection(tmdb_list)
    added_count = sum(1 for r in results if r and "id" in r)
    
    return ActionResponse(
        success=True,
        message=f"Processed collection of {len(tmdb_list)} movies. Successfully queued/verified {added_count} items."
    )

@mcp.tool
async def remove_movie(movie_id: int, delete_files: bool = False) -> ActionResponse:
    """Removes a movie from the Radarr library by its internal Radarr movie_id."""
    logger.info(f"Deleting movie ID {movie_id} (delete_files={delete_files})")
    res = await client.remove_movie(movie_id, delete_files=delete_files)
    if res is not None:
        return ActionResponse(
            success=True,
            message=f"Successfully removed movie ID {movie_id} from Radarr.",
            movie_id=movie_id
        )
    return ActionResponse(success=False, message=f"Failed to delete movie ID {movie_id}.")

if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=8000)