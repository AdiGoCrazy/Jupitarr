import logging
from os import getenv
from typing import Annotated, Any, Literal, Optional
from dotenv import load_dotenv
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field


class AgentState(BaseModel):
    messages: Annotated[list[AnyMessage], add_messages] = Field(
        default_factory=list, description="All Messages go here"
    )

class ActionResponse(BaseModel):
    """Standardized operational response for mutation actions."""
    success: bool
    message: str
    movie_id: Optional[int] = None

class MovieSearchResult(BaseModel):
    """Lightweight movie lookup result (TMDB + Radarr state)."""
    tmdb_id: int
    title: str
    year: int
    overview: str = Field(description="Short synopsis of the movie")
    in_library: bool = Field(description="True if already added to Radarr")
    has_file: bool = Field(description="True if downloaded and ready to watch")
    radarr_id: Optional[int] = Field(default=None, description="Radarr ID if in library")

class MovieSummary(BaseModel):
    """Compact representation of a movie in the existing library."""
    id: int = Field(description="Radarr internal library ID")
    title: str
    year: int
    monitored: bool
    has_file: bool = Field(description="True if downloaded and ready to watch")




        

    

    