import logging
from os import getenv
from typing import Annotated, Any, Literal, Optional,List
from dotenv import load_dotenv
from pydantic import Field
import requests
from util.log import setup_global_logging
from server.schemas import *
import httpx

setup_global_logging()
r_logger = logging.getLogger("radarr_client")

load_dotenv()
RADARR_API: str = getenv("RADARR_API","")
RADARR_URL: str = getenv("RADARR_URL", "http://localhost:7878")
    


class RadarrClient:
    """Asynchronous client for interacting with the Radarr v3 API."""

    def __init__(self,base_url:str = RADARR_URL,api_key: str = RADARR_API, timeout: float = 10.0) -> None:
        self.baseUrl = f"{base_url.rstrip('/')}/api/v3/"
        self.api_key = api_key
        self._client = httpx.AsyncClient(
            base_url=self.baseUrl,
            headers={
                "X-Api-Key": self.api_key,
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )
        r_logger.info("RadarrClient initialized (Async)")

    async def close(self) -> None:
        """Closes the underlying HTTP client pool cleanly."""
        await self._client.aclose()

    def _build_url(self, endpoint: str) -> str:
        return self.baseUrl + endpoint.lstrip("/")

    async def _req(
        self,
        method: Literal["GET", "PUT", "DEL", "POST"],
        endpoint: str,
        params: Optional[dict] = None,
        json_data: Optional[dict] = None,
    ) -> Any:
        endpoint = endpoint.lstrip("/")
        try:
            response = await self._client.request(method=method.upper(),url=endpoint,params=params,json=json_data)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            r_logger.error(f"HTTP Error [{method} {endpoint}: {e.response.status_code} - {e.response.text}]")
            return None
        except httpx.RequestError as e:
            r_logger.error(f"HTTP Error [{method} {endpoint}: {e}")
            return None

        
    async def system_status(self) -> Optional[dict]:
        res = await self._req(method="GET", endpoint="system/status")
        return res

    async def get_movies(self) -> List[dict]:
        res = await self._req(method="GET", endpoint="movie")
        return res

    async def get_movie_id(self, movie_id: int) -> Optional[dict]:
        res = await self._req(method="GET", endpoint=f"movie/{movie_id}")
        return res

    async def get_root_folders(self) -> List[dict]:
        res = await self._req(method="GET", endpoint="rootfolder")
        return res if isinstance(res,list) else []
    
    async def get_queue(self) -> Optional[dict]:
        res = await self._req(method="GET",endpoint="queue")
        return res

    async def lookup_movie_tmdb(self, tmdbid: int) -> Optional[dict]:
        res = await self._req(method="GET", endpoint="movie/lookup/tmdb", params={"tmdbId": tmdbid})
        return res
    
    async def lookup_movie_term(self,term:str) -> List[dict]:
        res = await self._req(method="GET",endpoint="movie/lookup",params={"term": term})

        return res if isinstance(res,list) else []

    async def remove_movie(self, movie_id: int,delete_files: bool = False) -> Optional[dict]:
        res = await self._req(method="DEL", endpoint=f"movie/{movie_id}",params={"deleteFiles": delete_files})
        return res


    async def add_movie(self, tmdbid: int, quality_profile_id: int = 1,root_folder_path: Optional[dict] = None)-> Optional[dict]:
        payload = await self.lookup_movie_tmdb(tmdbid=tmdbid)
        if not payload:
            r_logger.error(f"Failed to lookup movie with TMDB ID {tmdbid}")
            return None

        if payload.get("id", 0) > 0:
            r_logger.info(
                f"Movie '{payload.get('title')}' already exists in Radarr (ID: {payload['id']}). Skipping add."
            )
            return payload

        if not root_folder_path:
            folders = await self.get_root_folders()
            if not folders:
                r_logger.error("No root folders configured in Radarr.")
                return None
            root_folder_path = folders[0]["path"]

        payload.update(
            {
                "rootFolderPath": root_folder_path,
                "qualityProfileId": quality_profile_id,
                "monitored": True,
                "minimumAvailability": "announced",
                "tags": [1],
                "addOptions": {
                    "monitor": "movieOnly",
                    "searchForMovie": True,
                },
            }
        )

        res = await self._req(method="POST", endpoint="movie", json_data=payload)

        if res and "id" in res:
            r_logger.info(f"Triggering search for added movie ID: {res['id']}")
            await self._req(
                method="POST",
                endpoint="command",
                json_data={"name": "MoviesSearch", "movieIds": [res["id"]]},
            )
        return res

    async def find_collection_movie_tmdbid(self, tmdbid:int) -> List[int]:

        r_logger.debug(f"Add Collection by Movie tmdbid Triggered: {tmdbid}")
        movie_data = await self.lookup_movie_tmdb(tmdbid)

        if not movie_data or not movie_data.get("collection"):
            r_logger.warning(f"Movie TMDB ID {tmdbid} does not belong to a collection.")
            return []

        collection_id = movie_data["collection"].get("tmdbId")
        if not collection_id:
            return []

        return await self.find_collection_tmdbid(collection_id)

    async def find_collection_tmdbid(self,collection_tmdb_id:int) -> List[int]:
        r_logger.debug(f"Fetching collection TMDB ID: {collection_tmdb_id}")
        res = await self._req("GET", "collection", params={"tmdbId": collection_tmdb_id})

        if not res or not isinstance(res,list) or not res[0].get("movies"):
            return []

        return [m["tmdbId"] for m in res[0]["movies"] if "tmdbId" in m]
        

    async def download_collection(self, tmdbList: list[int]) -> List[Optional[dict]]:
        s_movie = []
        for i in tmdbList:
            a = await self.add_movie(i)
            s_movie.append(a)

        r_logger.info(s_movie)
        results = []
        for tmdb_id in tmdbList:
            res = await self.add_movie(tmdbid=tmdb_id)
            results.append(res)
        return results
    
