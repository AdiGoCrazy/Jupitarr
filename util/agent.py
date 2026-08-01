import asyncio
import json
import logging
import os
import sys
import warnings
from datetime import datetime
from typing import Annotated, Any, Dict, List, TypedDict


# Suppress non-critical transformers warnings (like missing PyTorch)
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

# Import readline to enable terminal line editing (arrow keys, history, etc.)
try:
    import readline
except ImportError:
    # Windows doesn't come with readline built-in; use pyreadline3 or gnureadline if installed
    try:
        import pyreadline3 as readline  # type: ignore
    except ImportError:
        pass

from fastmcp import Client
from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
    message_to_dict,
)
from langchain_core.tools import StructuredTool
from langchain_ollama import ChatOllama
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from pydantic import Field, create_model
from transformers import AutoTokenizer

from util.log import clear_log_file, setup_global_logging
from .prompts import SYSTEM_PROMPT

# Configure logging
setup_global_logging()
logger = logging.getLogger("agent")
MCP_SERVER_URL = "http://127.0.0.1:8000/mcp"
MODEL_NAME = "qwen2.5:3b"

# Initialize Qwen2.5 tokenizer dynamically for accurate context token calculation
logger.info("Loading Qwen2.5 tokenizer for accurate token counting...")
tokenizer = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-3B")


def count_qwen_tokens(messages: List[BaseMessage]) -> int:
    """
    Accurately counts tokens using the official Qwen2.5 tokenizer,
    accounting for ChatML formatting overhead per message.
    """
    total_tokens = 0
    for msg in messages:
        # ChatML format overhead (<|im_start|>role \n content <|im_end|>\n) is ~4 tokens per message
        total_tokens += 4
        
        # Count tool call payload tokens if present
        if hasattr(msg, "tool_calls") and msg.tool_calls: # type: ignore
            total_tokens += len(tokenizer.encode(str(msg.tool_calls))) # type: ignore

        # Count content tokens
        if msg.content:
            total_tokens += len(tokenizer.encode(str(msg.content)))
            
    # Add graph end / response primer overhead (~3 tokens)
    total_tokens += 3
    return total_tokens


# =====================================================================
# AGENT STATE DEFINITION
# =====================================================================
class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]
    user_id: str


# =====================================================================
# JSON STATE LOGGER
# =====================================================================
async def periodic_state_logger(
    get_state_fn, filename="agent_state.json", interval=3
):
    """
    Periodically dumps raw AgentState into a JSON file for machine consumption.
    Uses atomic writes (.tmp file replace) so external scripts never read incomplete data.
    """
    temp_filename = f"{filename}.tmp"

    while True:
        try:
            current_state: Dict[str, Any] = get_state_fn()

            # Build a fully serializable dictionary
            serialized_state = {}
            for key, val in current_state.items():
                if key == "messages" and isinstance(val, list):
                    # Convert LangChain BaseMessage objects into standard dicts
                    serialized_state[key] = [
                        message_to_dict(msg)
                        if hasattr(msg, "dict") or hasattr(msg, "type")
                        else msg
                        for msg in val
                    ]
                else:
                    serialized_state[key] = val

            # Calculate accurate context token size using Qwen tokenizer
            if "messages" in current_state and isinstance(current_state["messages"], list):
                try:
                    token_count = count_qwen_tokens(current_state["messages"])
                    serialized_state["context_token_count"] = token_count
                except Exception as token_err:
                    logger.warning(f"[Token Count Error]: {token_err}")
                    serialized_state["context_token_count"] = -1

            # Metadata timestamp
            serialized_state["_last_updated"] = datetime.now().isoformat()

            # Write to temp file and atomically replace target file
            with open(temp_filename, "w", encoding="utf-8") as f:
                json.dump(serialized_state, f, indent=2, ensure_ascii=False)

            os.replace(temp_filename, filename)

        except Exception as e:
            logger.error(f"[State Logger Error]: {e}")

        await asyncio.sleep(interval)


# =====================================================================
# FASTMCP TO LANGCHAIN TOOL CONVERTER (FIXED)
# =====================================================================
def convert_fastmcp_to_langchain_tool(tool, client: Client) -> StructuredTool:
    """Adapts a FastMCP tool dynamically into a LangChain StructuredTool with exact JSON schema parameters."""

    schema = {}
    if hasattr(tool, "inputSchema") and tool.inputSchema:
        schema = tool.inputSchema
    elif hasattr(tool, "parameters") and tool.parameters:
        schema = tool.parameters

    if isinstance(schema, dict):
        properties = schema.get("properties", {})
        required_fields = set(schema.get("required", []))
    else:
        properties = getattr(schema, "properties", {})
        required_fields = set(getattr(schema, "required", []))

    type_mapping = {
        "string": str,
        "number": float,
        "integer": int,
        "boolean": bool,
        "array": list,
        "object": dict,
    }

    fields = {}
    for prop_name, prop_info in properties.items():
        json_type = (
            prop_info.get("type", "string")
            if isinstance(prop_info, dict)
            else "string"
        )
        python_type = type_mapping.get(json_type, Any)
        description = (
            prop_info.get("description", "")
            if isinstance(prop_info, dict)
            else ""
        )

        if prop_name in required_fields:
            fields[prop_name] = (python_type, Field(description=description))
        else:
            fields[prop_name] = (
                python_type,
                Field(default=None, description=description),
            )

    args_schema = (
        create_model(f"{tool.name}Input", **fields) if fields else None
    )

    async def _arun(**kwargs):
        expected_params = list(properties.keys())

        if expected_params and not all(k in kwargs for k in expected_params):
            logger.info(
                f"[Schema Fix]: Remapping model args {kwargs} to expected schema {expected_params}"
            )
            mapped_kwargs = {}
            arg_values = list(kwargs.values())

            for idx, param_name in enumerate(expected_params):
                if param_name in kwargs:
                    mapped_kwargs[param_name] = kwargs[param_name]
                elif idx < len(arg_values):
                    mapped_kwargs[param_name] = arg_values[idx]

            kwargs = mapped_kwargs

        result = await client.call_tool(tool.name, kwargs)
        if hasattr(result, "content"):
            return "\n".join(
                [c.text for c in result.content if hasattr(c, "text")]  # type: ignore
            )
        return str(result)

    # Pure async creation without synchronous fallback deadlocks
    return StructuredTool.from_function(
        coroutine=_arun,
        name=tool.name,
        description=tool.description or "",
        args_schema=args_schema,
    )


# =====================================================================
# MAIN RUN LOOP
# =====================================================================
async def run_chat():
    logger.info(f"Connecting to FastMCP Server at {MCP_SERVER_URL}...")
    try:
        async with Client(MCP_SERVER_URL) as client:
            mcp_tools = await client.list_tools()
            langchain_tools = [
                convert_fastmcp_to_langchain_tool(t, client) for t in mcp_tools
            ]
            tools_by_name = {t.name: t for t in langchain_tools}

            logger.info(
                f"Connected to MCP Server. Discovered tools: {list(tools_by_name.keys())}"
            )

            llm = ChatOllama(model=MODEL_NAME).bind_tools(langchain_tools)

            async def call_model(state: AgentState):
                response = await llm.ainvoke(state["messages"])
                if response.content:
                    logger.info(f"[Thought/Response]: {response.content}")
                return {"messages": [response]}

            async def call_tools(state: AgentState):
                last_message = state["messages"][-1]
                tool_messages = []

                for tool_call in last_message.tool_calls:  # type: ignore
                    fn_name = tool_call["name"]
                    fn_args = tool_call["args"]
                    call_id = tool_call["id"]

                    logger.info(
                        f"[Action]: Calling tool '{fn_name}' with arguments {fn_args}"
                    )

                    if fn_name in tools_by_name:
                        try:
                            output = await tools_by_name[fn_name].ainvoke(fn_args)
                            logger.info(
                                f"[Observation]: Tool '{fn_name}' returned: {output}"
                            )
                            tool_messages.append(
                                ToolMessage(
                                    content=str(output), tool_call_id=call_id
                                )
                            )
                        except Exception as e:
                            error_msg = (
                                f"Error executing tool '{fn_name}': {str(e)}"
                            )
                            logging.error(f"[Observation Error]: {error_msg}")
                            tool_messages.append(
                                ToolMessage(
                                    content=error_msg, tool_call_id=call_id
                                )
                            )
                    else:
                        error_msg = f"Tool '{fn_name}' not found."
                        logging.warning(f"[Observation Warning]: {error_msg}")
                        tool_messages.append(
                            ToolMessage(content=error_msg, tool_call_id=call_id)
                        )

                return {"messages": tool_messages}

            def should_continue(state: AgentState):
                last_message = state["messages"][-1]
                if hasattr(last_message, "tool_calls") and last_message.tool_calls:  # type: ignore
                    return "tools"
                return END

            workflow = StateGraph(AgentState)
            workflow.add_node("agent", call_model)
            workflow.add_node("tools", call_tools)

            workflow.set_entry_point("agent")
            workflow.add_conditional_edges("agent", should_continue, ["tools", END])
            workflow.add_edge("tools", "agent")

            graph = workflow.compile()

            logger.info(
                "LangGraph ReAct Agent initialized. Starting interactive terminal session."
            )

            # Initialize full AgentState dictionary with all required keys
            current_state: AgentState = {
                "messages": [
                    SystemMessage(
                        content=(
                            SYSTEM_PROMPT
                        )
                    )
                ],
                "user_id": "usr_12345",  # Explicitly initialized
            }

            # Start background state logger task writing to agent_state.json
            logger_task = asyncio.create_task(
                periodic_state_logger(
                    lambda: current_state, filename="agent_state.json", interval=3
                )
            )

            # Welcome banner
            print("\n" + "=" * 50)
            print("🤖 AI Chatbot Initialized (Type 'exit' or 'quit' to stop)")
            print("📁 Dumping state to 'agent_state.json'")
            print("=" * 50)

            try:
                while True:
                    try:
                        # Offload blocking input() to a thread so logger continues running
                        user_input = await asyncio.to_thread(input, "\nYou: ")
                        user_input = user_input.strip()
                    except (KeyboardInterrupt, EOFError):
                        print("\nAI: Goodbye!")
                        break

                    if not user_input:
                        continue
                    if user_input.lower() in ("exit", "quit"):
                        logger.info("Exiting application session.")
                        print("AI: Goodbye!")
                        break

                    current_state["messages"].append(HumanMessage(content=user_input))
                    logger.info("[User]: " + user_input)

                    print("AI: Thinking...", end="\r", flush=True)

                    # Stream updates and keep current_state synced
                    async for event in graph.astream(
                        current_state, stream_mode="values"
                    ):
                        current_state = event  # type: ignore

                    # Clear "Thinking..."
                    print(" " * 30, end="\r")

                    # Output final message
                    last_message = current_state["messages"][-1]
                    if last_message.content:
                        print(f"AI: {last_message.content}")

            finally:
                # Cleanly stop background logging task on exit
                logger_task.cancel()
    except Exception as e:
        logger.error(f"Exception at connecting to client: {e}")
        logger.debug("Exiting...")
        print("Exiting due to error")


if __name__ == "__main__":
    clear_log_file()
    asyncio.run(run_chat())