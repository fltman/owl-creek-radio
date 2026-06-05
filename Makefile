# Owl Creek Radio (KOWL 99.3) — convenience targets.
# Backend runs on :8095, frontend on :5185. See README.md for details.
# Note: 'make backend' and 'make frontend' are long-running; run them in two terminals.

.DEFAULT_GOAL := help
.PHONY: help install install-backend install-frontend db backend frontend dev

help: ## Show available targets
	@echo "Owl Creek Radio — make targets:"
	@echo "  make install    Install backend venv + pip deps, and frontend npm deps"
	@echo "  make db         Init the database + seed the demo (context, 6 shows, beds)"
	@echo "  make backend    Run the FastAPI server (uvicorn, port 8095)"
	@echo "  make frontend   Run the Vite dev server (port 5185)"
	@echo "  make dev        How to run backend + frontend together (two terminals)"

install: install-backend install-frontend ## Install backend + frontend dependencies

install-backend: ## Backend: create venv and install Python deps
	cd backend && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt

install-frontend: ## Frontend: install npm deps
	cd frontend && npm install

db: ## Apply schema + seed singletons, then seed the Owl Creek demo data
	cd backend && . .venv/bin/activate && python -m app.init_db && python ../scripts/seed_demo.py

backend: ## Run the FastAPI server (uvicorn --reload on :8095)
	# --timeout-graceful-shutdown 1: on a code change, force-close lingering
	# connections (the browser's audio stream + heartbeat) after 1s instead of
	# hanging in "Waiting for connections to close" — so --reload actually reloads.
	cd backend && . .venv/bin/activate && uvicorn app.main:app --reload --port 8095 --timeout-graceful-shutdown 1

frontend: ## Run the Vite dev server (:5185)
	cd frontend && npm run dev

dev: ## Reminder: run the backend and frontend in two separate terminals
	@echo "Run these in two separate terminals:"
	@echo "  Terminal 1:  make backend    # FastAPI on http://localhost:8095"
	@echo "  Terminal 2:  make frontend   # Vite on  http://localhost:5185"
