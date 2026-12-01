# One image for the Temporal worker and the refund desk (different commands in k8s/refunds.yaml).
# stage 1: the desk UI (React + TypeScript + Tailwind) -> /web/static
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json* ./
RUN npm ci --no-audit --no-fund 2>/dev/null || npm install --no-audit --no-fund
COPY web/ .
RUN npx tsc --noEmit && npx vite build --outDir /web/static --emptyOutDir

# stage 2: worker + desk API
FROM python:3.12-slim
WORKDIR /app
COPY orchestrator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY orchestrator/*.py agents/agentkit.py ./
COPY desk/app.py desk.py
COPY --from=web /web/static static
ENV PYTHONUNBUFFERED=1
USER 1000
EXPOSE 8080
CMD ["python", "worker.py"]
