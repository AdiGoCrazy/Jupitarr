Radarr-Agent

Radarr-Agent is a privacy-focused, self-hosted, stateful AI agent that acts as an intelligent media library manager. Powered by LangGraph, FastMCP, and local LLMs via Ollama, Radarr-Agent integrates with your local media stack (Radarr, qBittorrent, Prowlarr, FlareSolverr) to help you search, monitor, and manage your movie library through natural language.

Technical Overview & Key Features

Local-First & Privacy-Focused: Operates entirely on local hardware using Ollama running Qwen2.5 (3B parameters) and containerized local services.

Model Context Protocol (MCP) Adapter: Dynamically converts tools exposed by a FastMCP server into native LangChain and LangGraph tool wrappers.

Asynchronous & Non-Blocking Execution: Built with python httpx and asyncio to prevent thread deadlocks during HTTP requests, tool invocation, and streaming.

Real-Time State Logging & Atomic File Writes: Periodically serializes active conversation state (agent_state.json) using atomic temporary file replacements (.tmp write prior to os.replace), preventing partial reads by external processes.

Token Usage Calculation: Uses HuggingFace AutoTokenizer configured for Qwen/Qwen2.5-3B to calculate exact ChatML message token counts (+4 tokens per message, +3 primer tokens).

Media Library File Awareness: Explicitly distinguishes between movies registered in Radarr (in_library == True) versus movies with downloaded media files ready to play (has_file == True).

Franchise & Collection Automation: Resolves TMDB movie collections to locate and queue entire film series.

Architecture & System Workflow

The system uses a ReAct (Reasoning + Acting) loop implemented in LangGraph to process incoming query strings, evaluate potential tool usage, execute asynchronous tools, and construct final responses.

                       +-------------------------+
                       |      User Terminal      |
                       +------------+------------+
                                    |
                                    v
                        +-----------------------+
                        |  LangGraph ReAct Loop |
                        |     (agent.py)        |
                        +-----------+-----------+
                                    |
           +------------------------+------------------------+
           |                                                 |
           v                                                 v
+----------------------+                         +-----------------------+
| Local Ollama Model   |                         |  FastMCP Server       |
| (qwen2.5:3b)         |                         |  (MCP Adapter)        |
+----------------------+                         +-----------+-----------+
                                                             |
                                                             v
                                                 +-----------------------+
                                                 | Async Radarr Client   |
                                                 | (client.py)           |
                                                 +-----------+-----------+
                                                             |
                                                             v
                                                 +-----------------------+
                                                 | Docker Media Stack    |
                                                 | Radarr | qBittorrent  |
                                                 | Prowlarr | FlareSolv. |
                                                 +-----------------------+


Infrastructure Topology & Services

The application relies on Docker Compose to orchestrate background indexers and downstream download clients:

Radarr (Port 7878): Manages movie library metadata, monitored status, quality profiles, and movie addition commands.

qBittorrent (Port 8081 WebUI, Port 6881 Torrenting): Download client handling torrent retrieval.

Prowlarr (Port 9696): Indexer proxy management integrating indexer search with Radarr.

FlareSolverr (Port 8191): Cloudflare challenge solver supporting Prowlarr indexer queries.

Tech Stack & Core Dependencies

Programming Language: Python >= 3.13

Agent Orchestration: LangGraph, LangChain, langchain-ollama, fastmcp

Model Backend: Ollama (qwen2.5:3b)

Tokenization: Transformers (Qwen/Qwen2.5-3B)

Network & Transport: httpx, HTTP FastMCP protocol

Package Management: uv or standard pip

Prerequisites & Installation

1. Prerequisites

Before setting up Radarr-Agent, ensure the following tools are operational on your host system:

Docker and Docker Compose

Python 3.13 or higher

Ollama running locally with the target model downloaded:

ollama run qwen2.5:3b


2. Infrastructure Deployment

Spin up the local media stack using Docker Compose:

docker compose up -d


Confirm that all services are operational:

Radarr interface: http://localhost:7878

qBittorrent interface: http://localhost:8081

Prowlarr interface: http://localhost:9696

FlareSolverr interface: http://localhost:8191

3. Environment Configuration

Create a .env file in the root project directory specifying your local credentials:

RADARR_URL=http://localhost:7878
RADARR_API=your_radarr_api_key_here


4. Dependency Installation

Clone the repository and install required packages:

git clone https://github.com/your-username/radarr-agent.git
cd radarr-agent

# Installing dependencies via uv
uv sync

# Alternatively, using standard pip
pip install -r pyproject.toml


Project Structure

.
├── agent.py          # Entry point containing the LangGraph ReAct workflow and atomic state logger
├── client.py         # Asynchronous Radarr v3 API client wrapper built with HTTPX
├── schemas.py        # Pydantic models defining input/output parameters for agent tools and state
├── prompts.py        # Core system prompts, operational rules, and few-shot guidance
├── log.py            # Logging configuration and HTTP client filter settings
├── docker-compose.yml# Container orchestration for media microservices
└── pyproject.toml    # Project configuration and dependency specifications


Operational Workflow & Rules

The agent operates under specific constraints defined in prompts.py:

Ready to Watch Status: A movie is considered playable only if has_file == True. If in_library == True but has_file == False, the agent reports that the item is downloading or monitored.

Targeted Search Prioritization: The agent always uses search_movie(term=...) for specific queries and reserves list_library_movies strictly for broad catalog requests.

Explicit User Confirmation: The agent requests confirmation before invoking mutation commands such as add_movie_to_library or delete_movie_from_library.

Usage Example

Ensure the FastMCP tool server is listening at http://127.0.0.1:8000/mcp.

Launch the agent CLI:

python -m agent


Sample interaction:

==================================================
AI Chatbot Initialized (Type 'exit' or 'quit' to stop)
Dumping state to 'agent_state.json'
==================================================

You: Do we have Inception ready to watch?
AI: Yes, Inception (2010) is in your library and ready to watch.

You: Can we watch Interstellar tonight?
AI: Interstellar is currently not in your movie library. Would you like me to add it for you?

You: Yes, please add it.
AI: Interstellar (2014) has been added to Radarr and is now queued for downloading.


Troubleshooting

MCP Server Connection Error: Verify that the FastMCP server is active and accessible on port 8000.

Tokenizer Warning or Missing Model: Ensure access to HuggingFace for downloading Qwen/Qwen2.5-3B tokenizer files upon initial initialization.

Radarr API Connection Failures: Verify that RADARR_API in .env matches the API key found under Settings > General in your Radarr Web UI.
