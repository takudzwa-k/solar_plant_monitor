# Solar Plant Monitor

A foundational backend and CLI for monitoring a simulated solar power plant in Zimbabwe. It provides a PostgreSQL 16 schema with strict constraints, a deterministic telemetry simulator with fault injection, safe transactional data ingestion with an audit trail for invalid readings, trapezoid-rule energy calculation, and a small command-line tool.

## Prerequisites

- Python 3.12
- Docker and Docker Compose

## Setup & Run

1. Create a local environment file from the example and set a strong password:
   ```bash
   cp .env.example .env
   # Replace POSTGRES_PASSWORD in .env with output of: openssl rand -hex 16
   ```

2. Create a virtual environment and install dependencies:
   ```bash
   python3.12 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

3. Start PostgreSQL 16:
   ```bash
   docker compose up -d
   ```

4. Seed the demo site (`Demo Solar Farm`, 50 kW, `Africa/Harare`), simulate data, and check status:
   ```bash
   .venv/bin/python -m app.cli seed
   .venv/bin/python -m app.cli simulate --days 3
   .venv/bin/python -m app.cli status
   ```

## Running Tests

Tests run automatically against a separate `solar_test` database and reset its schema before each test:

```bash
.venv/bin/pytest -v
```
