import asyncio
import logging
from typing import Annotated, Any, Dict, List, TypedDict

from fastmcp import Client
from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import StructuredTool
from langchain_ollama import ChatOllama
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from pydantic import Field, create_model

from log import clear_log_file, setup_global_logging

# Configure logging
setup_global_logging()
logger = logging.getLogger("agent")
MCP_SERVER_URL = "http://127.0.0.1:8000/mcp"
MODEL_NAME = "qwen2.5:3b"


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]


def convert_fastmcp_to_langchain_tool(tool, client: Client) -> StructuredTool:
    """Adapts a FastMCP tool dynamically into a LangChain StructuredTool with exact JSON schema parameters."""

    # 1. Safely extract JSON Schema from FastMCP tool instance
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

    # 2. Build precise Pydantic fields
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

    # Fallback to generic model if no properties extracted
    args_schema = (
        create_model(f"{tool.name}Input", **fields) if fields else None
    )

    # 3. Dynamic execution with positional/fallback argument mapping
    async def _arun(**kwargs):
        expected_params = list(properties.keys())

        # Fallback: Map positional x, y to expected parameter names (e.g., a, b)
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
                [c.text for c in result.content if hasattr(c, "text")]
            )
        return str(result)

    def _run(**kwargs):
        return asyncio.run(_arun(**kwargs))

    return StructuredTool.from_function(
        func=_run,
        coroutine=_arun,
        name=tool.name,
        description=tool.description or "",
        args_schema=args_schema,
    )


async def run_chat():
    logger.info(f"Connecting to FastMCP Server at {MCP_SERVER_URL}...")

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

            for tool_call in last_message.tool_calls:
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
            if hasattr(last_message, "tool_calls") and last_message.tool_calls:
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

        messages: List[BaseMessage] = [
            SystemMessage(
                content=(
                    "You are a ReAct AI agent connected to local tools. "
                    "When calling tools, inspect the required parameter names and use them precisely."
                )
            )
        ]

        # Welcome banner for a clean chatbot feel
        print("\n" + "=" * 50)
        print("🤖 AI Chatbot Initialized (Type 'exit' or 'quit' to stop)")
        print("=" * 50)

        while True:
            try:
                user_input = input("\nYou: ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nAI: Goodbye!")
                break

            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit"):
                logger.info("Exiting application session.")
                print("AI: Goodbye!")
                break

            messages.append(HumanMessage(content=user_input))
            logger.info("[User]: " + user_input)

            print("AI: Thinking...", end="\r", flush=True)

            async for event in graph.astream(
                {"messages": messages}, stream_mode="values"
            ):
                messages = event["messages"]

            # Clear the "Thinking..." line
            print(" " * 20, end="\r")

            # Extract the final AI message and render it
            last_message = messages[-1]
            if last_message.content:
                print(f"AI: {last_message.content}")


if __name__ == "__main__":
    clear_log_file()
    asyncio.run(run_chat())