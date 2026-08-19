.PHONY: up down logs logs-backend logs-frontend logs-all

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f admin_backend client_backend whatsapp_bridge

logs-backend:
	docker compose logs -f admin_backend client_backend whatsapp_bridge

logs-frontend:
	docker compose logs -f admin_frontend client_frontend

logs-all:
	docker compose logs -f