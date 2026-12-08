# AI FDE Agentic Interview Assistant (GCP + Cloud Run + Google ADK)

MVP implementation of the **AI Forward Deployed Engineer (AI FDE)** agentic chat assistant built on **Google ADK**, **FastAPI**, **Vertex AI Gemini**, and **Cloud Run**.

## Architecture & Design Docs
- [requirements.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/requirements.md)
- [high_level_design.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/high_level_design.md)
- [reference_architecture.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/reference_architecture.md)
- [c4_architecture.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/c4_architecture.md)
- [adr_001_google_adk_orchestration.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/adr_001_google_adk_orchestration.md)
- [implementation_plan.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/implementation_plan.md)

## Quick Start (Local MVP)

1. Copy `.env.example` to `.env` (defaults to `USE_MOCK_LLM=true` and SQLite for zero-cost offline testing; set `USE_MOCK_LLM=false`, `PROJECT_ID`, and `LOCATION` to use live Vertex AI Gemini).
2. Create a local virtual environment and install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
3. Run tests and the golden persona evaluation gate:
   ```powershell
   .\.venv\Scripts\pytest -q
   .\.venv\Scripts\python evals/run_evals.py
   ```
4. Start the unified MVP app (Web Chat UI + Hiring Manager Console):
   ```powershell
   .\.venv\Scripts\uvicorn services.web_bff.app:app --reload --port 8080
   ```
   - Open `http://127.0.0.1:8080/admin` to upload/paste a resume and generate a candidate interview link.

## GCP Cloud Run Deployment
- Provision Phase 0/1 resources (Artifact Registry, Secret Manager, GCS, Pub/Sub, Cloud Armor): `infra/terraform/`
- Run CI/CD build, test, eval gate, Artifact Registry push, and Cloud Run deployment: `deploy/cloudbuild.yaml`
