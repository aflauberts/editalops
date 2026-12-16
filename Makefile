.DEFAULT_GOAL := help
COMPOSE := docker compose
RUN := $(COMPOSE) exec -T api

help: ## Lista os comandos
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS=":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

.env:
	cp .env.example .env

up: .env ## Sobe toda a stack (db, ollama, api, ui)
	$(COMPOSE) up -d --build

up-gpu: .env ## Sobe com GPU NVIDIA para o Ollama
	$(COMPOSE) -f docker-compose.yml -f docker-compose.gpu.yml up -d --build

up-obs: .env ## Sobe com Langfuse (observabilidade)
	$(COMPOSE) --profile observability up -d --build

down: ## Para a stack
	$(COMPOSE) down

reset: ## Para e apaga volumes (banco e modelos)
	$(COMPOSE) down -v

logs: ## Acompanha logs da API
	$(COMPOSE) logs -f api

seed: ## Ingere o edital de exemplo e o guia da Lei 14.133
	$(RUN) editalops seed

analyze: ## Roda a análise no último edital ingerido
	$(RUN) editalops analyze --latest

ask: ## Pergunta livre. Ex.: make ask Q="Qual o prazo de impugnação?"
	$(RUN) editalops ask "$(Q)"

eval: ## Avaliação de recuperação (vector x text x hybrid)
	$(RUN) python evals/retrieval_eval.py

eval-e2e: ## Avaliação ponta-a-ponta (detecção de cláusulas plantadas)
	$(RUN) python evals/e2e_eval.py

test: ## Testes unitários (sem banco/LLM)
	pytest -q

lint: ## Lint
	ruff check src tests evals

# ---- Dentro do devcontainer ----
dev-api: ## API com reload (devcontainer)
	uvicorn editalops.api:app --host 0.0.0.0 --port 8000 --reload --app-dir src

dev-ui: ## UI Streamlit (devcontainer)
	streamlit run src/editalops/ui/app.py --server.port=8501 --server.address=0.0.0.0

.PHONY: help up up-gpu up-obs down reset logs seed analyze ask eval eval-e2e test lint dev-api dev-ui
