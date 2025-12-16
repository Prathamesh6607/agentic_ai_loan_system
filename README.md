# Agentic AI Loan Chat PoC

This repository contains a lightweight Proof-of-Concept for an Agentic AI chatbot that orchestrates loan processing (MasterAgent + Worker AIs) and integrates with local Ollama and n8n behind a reverse proxy.

Key features in this PoC:
- Flask frontend on port `5678` served with HTTPS (self-signed for dev).
- JWT sessions for authentication.
- Input sanitization with `bleach`.
- MasterAgent that delegates to Worker AIs which call Ollama and n8n.
- Simple RBAC for roles: `customer`, `worker`, `admin`.
- Audit logging to `audit.log` and encryption helpers using Fernet.

**🔄 End-to-End Workflow (Customer → MasterAgent → Workers → Sanction Letter)**

1) Customer Entry (Frontend on port `5678`)
- User arrives to the chat UI (landing from ad or email).
- Chat UI collects input; inputs are sanitized client- and server-side before use.
- A session is created and a JWT token is issued by `POST /api/session` (PoC: no password).

2) Master Agent (Backend orchestrator)
- Frontend sends requests (loan or conversational) with JWT in `Authorization` header.
- MasterAgent receives intent and decides the workflow path (Verification → Underwriting → Sanctioning).
- Every step is recorded in `audit.log` with sensitive fields masked.

3) Worker AI: Verification (n8n)
- MasterAgent calls signed n8n webhooks (HMAC + shared secret) for KYC and fraud checks.
- n8n runs document parsing, ID verification, and returns `Verified`/`Failed`.
- n8n must be behind a reverse proxy and protected with API keys; webhooks validated with `X-N8N-Signature`.

4) Worker AI: Underwriting (Ollama LLM)
- If verified, MasterAgent calls the local Ollama LLM (via `agents.workers.call_ollama`) behind the reverse proxy.
- Prompts are sanitized to reduce injection risk.
- Ollama evaluates risk and returns `Eligible`/`Not Eligible` and scoring info used by the MasterAgent.

5) Worker AI: Sanctioning
- If eligible, MasterAgent triggers n8n sanction workflow which prepares a sanction letter.
- The service persists the sanction letter encrypted at rest (`letters/<request_id>.enc`) using Fernet.
- The letter is delivered instantly via the chatbot UI and optionally emailed via an n8n email webhook.
- Consent and each action are logged in the audit trail.

6) Customer Output
- The chatbot shows a friendly message and provides the sanction letter for download.
- If rejected, the chatbot politely explains reasons and suggests alternatives.

Security
- TLS in transit, vaults for secrets in production, RBAC for services, and audit logs for compliance.
- Sensitive fields are masked in logs and encrypted at rest.


Requirements

Quick setup (Windows cmd.exe)

1. Copy `.env.example` to `.env` and fill secrets (or export env vars):

Docker Compose (local end-to-end test)

1. The repository includes a `docker-compose.yml` that starts:
  - `flask-app` (this PoC)
  - `n8n` (official image)
  - `ollama_stub` (simple LLM stub)
  - `nginx` reverse proxy on port `6333` routing `/v1/generate` to the stub and `/webhook/` to n8n.

2. Start the stack (Linux/macOS or Windows WSL recommended):

```
docker-compose up --build
```

3. Import n8n workflows: open the n8n web UI (if exposed) and import the JSON files in `n8n_workflows/` (verify.json, sanction.json, email.json) as workflows.

4. The Flask app will be reachable on `http://localhost:5678` (dev mode) and Ollama/n8n reverse-proxied at `https://localhost:6333`.


```
set FLASK_SECRET_KEY=change_this
set JWT_SECRET=change_this
set FERNET_KEY=<base64-32-byte-key-from-Fernet.generate_key()>
set OLLAMA_API_KEY=... 
set OLLAMA_URL=https://localhost:6333
set N8N_WEBHOOK_SECRET=change_webhook_secret
set ADMIN_USER=admin
set ADMIN_PASSWORD=admin-pass
```

2. Create virtualenv and install:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

3. Generate self-signed cert (PowerShell):

```
powershell -File scripts\generate_self_signed_cert.ps1
```

Or use mkcert for a more convenient local cert workflow.

4. Start Flask app:

```
set FLASK_APP=app.py
python app.py
```

The app listens on `https://localhost:5678`.

n8n setup (workflow & signed webhook)

1. Create a new HTTP Request Trigger (Webhook) in n8n. Note its webhook path.
2. For each webhook you create (e.g., `/webhook/verify` and `/webhook/sanction`), add a first node that validates the `X-N8N-Signature` header:
   - Add a Function node that computes HMAC-SHA256 of the raw request body using the shared secret `N8N_WEBHOOK_SECRET` and compares with `X-N8N-Signature` header. If mismatch, return error.
3. Verification workflow (`/webhook/verify`): perform simulated KYC checks (e.g., call external API or use a simple Decision node). Return `{ verified: true, details: {...} }`.
4. Sanctioning workflow (`/webhook/sanction`): receive verification and underwriting results, then generate a sanction letter. You can call Ollama from n8n using an HTTP request node pointed at `https://localhost:6333/v1/generate` with `Authorization: Bearer <OLLAMA_API_KEY>`. Finally return a JSON with `sanction_letter_url` or the letter text.

How the pieces integrate
- Frontend (`/api/loan`) sends sanitized loan request to Flask with JWT auth.
- Flask MasterAgent delegates to Worker AIs:
  - Calls n8n webhook `/webhook/verify` (signed HMAC header) to verify applicant.
  - Calls Ollama (`/v1/generate`) to run underwriting logic using LLM.
  - Calls n8n webhook `/webhook/sanction` to create sanction letter and capture final result.

Security notes
- Always provide real TLS certs for production.
- Use a secrets manager (e.g., Azure Key Vault, AWS Secrets Manager, HashiCorp Vault) instead of env vars for production.
- The PoC disables SSL verification when calling local services for convenience; enable verification in production.
- Audit logs are written to `audit.log` in JSON-like entries for compliance.

Next steps
- Harden the communication with mutual TLS between services.
- Replace in-memory storage with a database and encrypt columns.
- Add more detailed RBAC and token revocation.
