PY ?= .venv/bin/python

setup:            ## create venv, install Python and web dependencies
	uv venv --python 3.12 .venv && uv pip install --python $(PY) -e ".[dev]"
	cd web && npm install

data:             ## regenerate the three demo datasets and the eval answers
	$(PY) scripts/generate_datasets.py && $(PY) scripts/build_eval_questions.py

api:              ## run the FastAPI backend on :8000 (auto-reload)
	$(PY) -m uvicorn analyst.server:app --reload --port 8000 --app-dir src

web:              ## run the Vite dev server on :5173 (proxies /api to :8000)
	cd web && npm run dev

dev:              ## run backend and frontend together
	$(MAKE) -j2 api web

build:            ## build the frontend into web/dist (then `make serve` serves it)
	cd web && npm run build

serve:            ## one process: API + built frontend on :8000
	$(PY) -m uvicorn analyst.server:app --port 8000 --app-dir src

test:             ## offline tests (guardrails, grounding, agent loop, API) + frontend typecheck
	$(PY) -m pytest -q
	cd web && npm run typecheck

docker:           ## build and run everything in Docker on :8000 (one command)
	docker compose up --build

eval:             ## run the full eval against the Claude API (costs money)
	$(PY) eval/run_eval.py

.PHONY: setup data api web dev build serve test eval docker
