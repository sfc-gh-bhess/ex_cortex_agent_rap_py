from fastapi import FastAPI, Depends, HTTPException, status, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from jose import JWTError, jwt
from pydantic import BaseModel
from typing import AsyncGenerator, Dict, Any, List, Optional
import json
import os
import httpx
from datetime import datetime, timedelta, timezone
import logging
import traceback


class LoginRequest(BaseModel):
    username: str
    password: str


class MessagesRequest(BaseModel):
    messages: list


JWT_SECRET = os.environ.get("BACKEND_JWT_SECRET", "dev-secret-change-me")
JWT_ALG = "HS256"
JWT_EXP_MINUTES = int(os.environ.get("BACKEND_JWT_EXP_MINUTES", "1440"))

# Snowflake/Cortex config
SNOWFLAKE_URL = os.environ.get("SNOWFLAKE_URL", "")
SNOWFLAKE_PAT = os.environ.get("SNOWFLAKE_PAT", "")
SEMANTIC_MODEL_PATH = os.environ.get("SEMANTIC_MODEL_PATH", "")
SEARCH_SERVICE_PATH = os.environ.get("SEARCH_SERVICE_PATH", "")
WAREHOUSE = os.environ.get("SNOWFLAKE_WAREHOUSE", "SALES_INTELLIGENCE_WH")
TIMEZONE = os.environ.get("SNOWFLAKE_TIMEZONE", "America/Los_Angeles")


def load_users() -> Dict[str, str]:
    users_path = os.path.join(os.path.dirname(__file__), "users.json")
    with open(users_path, "r", encoding="utf-8") as f:
        return json.load(f)


def create_access_token(subject: str) -> str:
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=JWT_EXP_MINUTES)
    payload = {"sub": subject, "iat": int(now.timestamp()), "exp": int(expire.timestamp())}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def authenticate_user(username: str, password: str) -> bool:
    users = load_users()
    stored = users.get(username)
    return stored is not None and stored == password


async def get_current_user(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing token")
    token = auth.split(" ", 1)[1]
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        username = payload.get("sub")
        if not username:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        return username
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")


logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("FRONTEND_ORIGIN", "*")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/login")
async def login(body: LoginRequest):
    logging.info(f"Login attempt for user='{body.username}'")
    if not authenticate_user(body.username, body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    token = create_access_token(body.username)
    return {"ok": True, "token": token}


def build_cortex_body(messages: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "model": "claude-4-sonnet",
        "experimental": {"EnableRelatedQueries": True},
        "messages": messages,
        "tools": [
            {"tool_spec": {"type": "cortex_search", "name": "search1"}},
            {"tool_spec": {"type": "cortex_analyst_text_to_sql", "name": "analyst1"}},
            {"tool_spec": {"type": "data_to_chart", "name": "data_to_chart"}},
            {"tool_spec": {"type": "sql_exec", "name": "sql_exec"}},
        ],
        "tool_resources": {
            "analyst1": {"semantic_model_file": SEMANTIC_MODEL_PATH},
            "search1": {"name": SEARCH_SERVICE_PATH, "max_results": 10},
        },
    }


async def cortex_sse(client: httpx.AsyncClient, body: Dict[str, Any]) -> httpx.Response:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {SNOWFLAKE_PAT}",
    }
    url = f"{SNOWFLAKE_URL}/api/v2/cortex/agent:run"
    logging.info(f"POST {url}")
    try:
        return await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as e:
        logging.error(f"Error calling Cortex agent: {e}")
        raise


async def execute_sql(client: httpx.AsyncClient, username: str, sql: str) -> Dict[str, Any]:
    stmt = f"SET TENANT = '{username}'; {sql}"
    url = f"{SNOWFLAKE_URL}/api/v2/statements"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "cortex-agent-rap/1.0",
        "Authorization": f"Bearer {SNOWFLAKE_PAT}",
    }
    payload = {
        "statement": stmt,
        "warehouse": WAREHOUSE,
        "parameters": {
            "MULTI_STATEMENT_COUNT": "2",
            "BINARY_OUTPUT_FORMAT": "HEX",
            "DATE_OUTPUT_FORMAT": "YYYY-Mon-DD",
            "TIME_OUTPUT_FORMAT": "HH24:MI:SS",
            "TIMESTAMP_LTZ_OUTPUT_FORMAT": "",
            "TIMESTAMP_NTZ_OUTPUT_FORMAT": "YYYY-MM-DD HH24:MI:SS.FF3",
            "TIMESTAMP_TZ_OUTPUT_FORMAT": "",
            "TIMESTAMP_OUTPUT_FORMAT": "YYYY-MM-DD HH24:MI:SS.FF3 TZHTZM",
            "TIMEZONE": TIMEZONE,
        },
    }
    logging.info("Executing SQL via /api/v2/statements")
    logging.info(payload)
    resp = await client.post(url, headers=headers, json=payload)
    resp.raise_for_status()
    logging.info("SQL execution response")
    logging.info(resp.json())
    return resp.json()


def parse_sse_lines(buffer: str) -> List[str]:
    # Split on double newlines between events
    events = buffer.split("\n\n")
    return [e for e in events if e.strip()]


def iter_event_data(event_block: str) -> List[str]:
    # Extract all data: lines within the block
    data_lines: List[str] = []
    for line in event_block.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[len("data:") :].strip())
    return data_lines


async def stream_cortex_with_sql(username: str, initial_messages: List[Dict[str, Any]]) -> AsyncGenerator[bytes, None]:
    async with httpx.AsyncClient(timeout=None) as client:
        messages = list(initial_messages)

        # First agent run
        body = build_cortex_body(messages)
        logging.info("Starting first Cortex agent run stream")
        logging.info(body)
        resp = await cortex_sse(client, body)
        if resp.status_code >= 400:
            # Forward error as a single SSE event
            raw = await resp.aread()
            message = raw.decode("utf-8", errors="ignore")
            logging.error(f"Cortex agent error {resp.status_code}: {message}")
            error_evt = {"code": resp.status_code, "message": message}
            yield f"data: {json.dumps(error_evt)}\n\n".encode()
            return

        # Stream first response, detect SQL
        partial_buffer = ""
        found_sql: Optional[str] = None
        async for chunk in resp.aiter_text():
            if not chunk:
                continue
            logging.info(chunk)
            partial_buffer += chunk
            while "\n\n" in partial_buffer:
                block, _, partial_buffer = partial_buffer.partition("\n\n")
                for data_line in iter_event_data(block):
                    try:
                        evt = json.loads(data_line)
                    except json.JSONDecodeError:
                        yield f"data: {data_line}\n\n".encode()
                        continue

                    # Forward event downstream
                    logging.info(evt)
                    yield f"data: {json.dumps(evt)}\n\n".encode()

                    # Detect SQL in tool_results
                    try:
                        delta = evt.get("delta", {})
                        contents = delta.get("content", [])
                        if isinstance(contents, dict) and len(contents) == 1:
                            messages.append({"id": "5NTxwRPsWBBfqzX1jxzFe1", "role": "assistant", "content": contents})
                        if isinstance(contents, list) and len(contents) > 1:
                            messages.append({"id": "5NTxwRPsWBBfqzX1jxzFe1", "role": "assistant", "content": contents[:-1]})
                            tool_results = contents[1]
                            if isinstance(tool_results, dict) and tool_results.get("tool_results"):
                                sql = (
                                    tool_results["tool_results"]["content"][0]
                                    .get("json", {})
                                    .get("sql")
                                )
                                if sql:
                                    logging.info("Detected SQL in tool_results; will execute SQL")
                                    found_sql = sql
                                    break
                    except Exception:
                        pass
                if found_sql is not None:
                    break
            if found_sql is not None:
                break

        if not found_sql:
            # Stream ended with no sql execution needed
            yield b"data: [DONE]\n\n"
            return

        # Execute SQL
        sql = found_sql
        table_data = await execute_sql(client, username, sql)
        # Emit a synthetic tool_result event with fetched_table hint for frontend to render table
        # synthesized = {
        #     "delta": {
        #         "content": [
        #             {"type": "tool_use", "tool_use": {"name": "sql_exec"}},
        #             {
        #                 "type": "tool_results",
        #                 "tool_results": {
        #                     "name": "sql_exec",
        #                     "content": [{"type": "json", "json": table_data}],
        #                 },
        #             },
        #         ]
        #     }
        # }
        # yield f"data: {json.dumps(synthesized)}\n\n".encode()

        # Call agent again with an injected user message that references the statement handle
        try:
            statement_handle = table_data.get("statementHandles", [None, None])[1]
            if not statement_handle:
                # fallback older field name
                statement_handle = table_data.get("statementHandle")
        except Exception:
            statement_handle = None

        if statement_handle:
            sql_exec_user_message = {
                "id": "injected-sql-exec",
                "role": "user",
                "content": [
                    {
                        "type": "tool_results",
                        "tool_results": {
                            "name": "sql_exec",
                            "content": [
                                {"type": "json", "json": {"query_id": statement_handle}}
                            ],
                        },
                    }
                ],
            }
            messages = messages + [sql_exec_user_message]

        body2 = build_cortex_body(messages)
        logging.info("Starting second Cortex agent run stream after SQL execution")
        logging.info(body2)
        resp2 = await cortex_sse(client, body2)
        if resp2.status_code >= 400:
            raw = await resp2.aread()
            message = raw.decode("utf-8", errors="ignore")
            logging.error(f"Cortex agent (second run) error {resp2.status_code}: {message}")
            error_evt = {"code": resp2.status_code, "message": message}
            yield f"data: {json.dumps(error_evt)}\n\n".encode()
            return

        # Stream the second response fully to the client
        partial_buffer = ""
        async for chunk in resp2.aiter_text():
            if not chunk:
                continue
            partial_buffer += chunk
            while "\n\n" in partial_buffer:
                block, _, partial_buffer = partial_buffer.partition("\n\n")
                for data_line in iter_event_data(block):
                    try:
                        evt = json.loads(data_line)
                    except json.JSONDecodeError:
                        yield f"data: {data_line}\n\n".encode()
                        continue
                    yield f"data: {json.dumps(evt)}\n\n".encode()
        yield b"data: [DONE]\n\n"


@app.post("/agent/run")
async def agent_run(body: MessagesRequest, username: str = Depends(get_current_user)):
    logging.info(f"/agent/run start user='{username}', messages_count={len(body.messages)}")
    if not SNOWFLAKE_URL or not SNOWFLAKE_PAT:
        logging.error("Snowflake backend not configured: missing SNOWFLAKE_URL or SNOWFLAKE_PAT")
        async def config_error_gen() -> AsyncGenerator[bytes, None]:
            error_evt = {"code": 500, "message": "Snowflake backend not configured"}
            yield f"data: {json.dumps(error_evt)}\n\n".encode()
            yield b"data: [DONE]\n\n"
        return StreamingResponse(config_error_gen(), media_type="text/event-stream")

    async def event_generator() -> AsyncGenerator[bytes, None]:
        try:
            async for chunk in stream_cortex_with_sql(username, body.messages):
                yield chunk
        except Exception as e:
            logging.error("Unhandled error in event stream: %s\n%s", str(e), traceback.format_exc())
            error_evt = {"code": 500, "message": f"Internal server error: {str(e)}"}
            yield f"data: {json.dumps(error_evt)}\n\n".encode()
            yield b"data: [DONE]\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/me")
async def me(username: str = Depends(get_current_user)):
    return {"username": username}


