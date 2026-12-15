# Cortex Agents with Row Access Policies and React (with FastAPI Backend) 

This repo shows a React frontend paired with a Python FastAPI backend that integrates with Snowflake Cortex Agents. The backend handles login (JWT), calls to `/api/v2/cortex/agent:run`, streams results to the frontend, detects SQL tool output, executes SQL via `/api/v2/statements`, and continues streaming.

There is a Snowflake Notebook (`.ipynb`) file you can import into Snowflake to prepare the environment.

## Backend (FastAPI)

1. Set environment variables (example):
```
BACKEND_JWT_SECRET=change-me
SNOWFLAKE_URL=https://<ACCOUNT LOCATOR>.snowflakecomputing.com
SNOWFLAKE_PAT=<PROGRAMMATIC ACCESS TOKEN>
SEMANTIC_MODEL_PATH=@SALES_INTELLIGENCE.DATA.MODELS/sales_metrics_model.yaml
SEARCH_SERVICE_PATH=SALES_INTELLIGENCE.DATA.SALES_CONVERSATION_SEARCH
SNOWFLAKE_WAREHOUSE=SALES_INTELLIGENCE_WH
SNOWFLAKE_TIMEZONE=America/Los_Angeles
FRONTEND_ORIGIN=http://localhost:3000
```

2. Install and run:
```
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

`backend/users.json` contains demo users (username=password).

## Frontend (Next.js/React)

1. Install deps:
```
cd frontend
pnpm i
```

2. Set the env var for backend:
```
export NEXT_PUBLIC_BACKEND_URL=http://localhost:8000
```

3. Run:
```
pnpm dev
```

4. Log in on `/login` using a username from `backend/users.json` (password is same as username). The frontend stores a backend JWT and uses it for all requests to the backend.

Try different users and ask: `What are the biggest deals won and lost?`
