# GCP Deployment Walkthrough — AI FDE Agentic Interview Assistant

Step-by-step commands to provision GCP services, guardrails, secrets, CI/CD pipelines, and Cloud Run services (matching [reference_architecture.md](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/reference_architecture.md) and [cloudbuild.yaml](file:///E:/Interview%20Assistant%20Agent%20with%20GCP/deploy/cloudbuild.yaml)).

---

## Values Used Throughout

```bash
export PROJECT_ID="your-gcp-project-id"
export REGION="us-central1"
export LOCATION="us-central1"
export AR_REPO="fde-assistant"
export GCS_BUCKET_NAME="fde-interview-artifacts-${PROJECT_ID}"
export MODEL_ARMOR_LOCATION="us"
export MODEL_ARMOR_TEMPLATE_ID="fde-interview-guardrail"
export SQL_INSTANCE="fde-interview-pg"
export DB_NAME="fde_interview"
export DB_USER="fde_app"
```

---

## Step 1 — Authenticate & Enable Required GCP APIs

```bash
gcloud auth login
gcloud config set project "$PROJECT_ID"
gcloud auth application-default login
gcloud auth application-default set-quota-project "$PROJECT_ID"

gcloud services enable \
  run.googleapis.com \
  aiplatform.googleapis.com \
  modelarmor.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com \
  storage.googleapis.com \
  pubsub.googleapis.com \
  sqladmin.googleapis.com \
  compute.googleapis.com \
  --project="$PROJECT_ID"
```

---

## Step 2 — Artifact Registry & Cloud Storage

```bash
# Docker repository for all 4 Cloud Run services
gcloud artifacts repositories create "$AR_REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="AI FDE Interview Assistant container images"

# Resume & Scorecard export bucket (uniform access, no public access)
gcloud storage buckets create "gs://${GCS_BUCKET_NAME}" \
  --location="$REGION" \
  --uniform-bucket-level-access \
  --public-access-prevention
```

---

## Step 3 — Model Armor Guardrail Template

```bash
gcloud model-armor templates create "$MODEL_ARMOR_TEMPLATE_ID" \
  --location="$MODEL_ARMOR_LOCATION" \
  --project="$PROJECT_ID" \
  --pi-and-jailbreak-filter-settings-enforcement=enabled \
  --pi-and-jailbreak-filter-settings-confidence-level=high \
  --basic-config-filter-enforcement=enabled \
  --rai-settings-filters=confidenceLevel=high,filterType=HATE_SPEECH \
  --rai-settings-filters=confidenceLevel=high,filterType=HARASSMENT \
  --rai-settings-filters=confidenceLevel=high,filterType=DANGEROUS \
  --rai-settings-filters=confidenceLevel=high,filterType=SEXUALLY_EXPLICIT \
  --malicious-uri-filter-settings-enforcement=enabled
```

---

## Step 4 — Cloud SQL (PostgreSQL) & Secret Manager

```bash
# Create PostgreSQL 16 instance (use --tier=db-f1-micro for dev/MVP; HA + larger tier for prod)
gcloud sql instances create "$SQL_INSTANCE" \
  --database-version=POSTGRES_16 \
  --tier=db-f1-micro \
  --region="$REGION"

gcloud sql databases create "$DB_NAME" --instance="$SQL_INSTANCE"

export DB_PASS="$(openssl rand -hex 24)"
gcloud sql users create "$DB_USER" --instance="$SQL_INSTANCE" --password="$DB_PASS"

export CONN_NAME="$(gcloud sql instances describe "$SQL_INSTANCE" --format='value(connectionName)')"
export DSN="postgresql+psycopg://${DB_USER}:${DB_PASS}@/${DB_NAME}?host=/cloudsql/${CONN_NAME}"
export JWT_SECRET="$(openssl rand -hex 32)"

# Store secrets in Google Cloud Secret Manager
printf '%s' "$JWT_SECRET" | gcloud secrets create candidate-jwt-signing-key --data-file=-
printf '%s' "$DSN" | gcloud secrets create cloudsql-app-dsn --data-file=-
```

---

## Step 5 — Service Accounts & Least-Privilege IAM

```bash
for svc in web-bff orchestrator ingestion evaluator; do
  gcloud iam service-accounts create "sa-${svc}" --display-name="AI FDE ${svc}"
done

# Vertex AI & Model Armor access
for svc in orchestrator ingestion evaluator; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:sa-${svc}@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role="roles/aiplatform.user"
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:sa-${svc}@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role="roles/cloudsql.client"
  gcloud secrets add-iam-policy-binding cloudsql-app-dsn \
    --member="serviceAccount:sa-${svc}@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role="roles/secretmanager.secretAccessor"
done

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:sa-orchestrator@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/modelarmor.user"

gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET_NAME}" \
  --member="serviceAccount:sa-ingestion@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/storage.objectAdmin"
gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET_NAME}" \
  --member="serviceAccount:sa-evaluator@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/storage.objectAdmin"

# web-bff needs Cloud SQL, JWT secret, and Cloud Run invoker on internal services
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:sa-web-bff@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/cloudsql.client"
gcloud secrets add-iam-policy-binding candidate-jwt-signing-key \
  --member="serviceAccount:sa-web-bff@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
gcloud secrets add-iam-policy-binding cloudsql-app-dsn \
  --member="serviceAccount:sa-web-bff@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
```

---

## Step 6 — Pub/Sub Evaluation Topic & Push Subscription

```bash
gcloud pubsub topics create interview-evaluation-dlq
gcloud pubsub topics create interview-evaluation-jobs

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:sa-orchestrator@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/pubsub.publisher"
```

---

## Step 7 — Run CI/CD Pipeline (Tests + Golden Evals + Artifact Registry + Cloud Run)

```bash
# Runs pytest + evals/run_evals.py, builds all 4 containers, pushes to Artifact Registry, and deploys to Cloud Run
gcloud builds submit \
  --config=deploy/cloudbuild.yaml \
  --substitutions=_REGION="$REGION",_AR_REPO="$AR_REPO",_ENV="prod" \
  .
```

After the first deploy, grant `sa-web-bff` permission to invoke the internal services, attach the Cloud SQL Unix socket `--add-cloudsql-instances="$CONN_NAME"`, and bind the Pub/Sub push subscription to `evaluator-service`:

```bash
for svc in orchestrator-service ingestion-service evaluator-service; do
  gcloud run services update "$svc" \
    --region="$REGION" \
    --service-account="sa-${svc%-service}@${PROJECT_ID}.iam.gserviceaccount.com" \
    --add-cloudsql-instances="$CONN_NAME"

  gcloud run services add-iam-policy-binding "$svc" \
    --region="$REGION" \
    --member="serviceAccount:sa-web-bff@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role="roles/run.invoker"
done

gcloud run services update web-bff \
  --region="$REGION" \
  --service-account="sa-web-bff@${PROJECT_ID}.iam.gserviceaccount.com" \
  --add-cloudsql-instances="$CONN_NAME"

export EVAL_URL="$(gcloud run services describe evaluator-service --region="$REGION" --format='value(status.url)')"
gcloud pubsub subscriptions create interview-evaluation-push \
  --topic=interview-evaluation-jobs \
  --push-endpoint="${EVAL_URL}/internal/pubsub/evaluate" \
  --push-auth-service-account="sa-evaluator@${PROJECT_ID}.iam.gserviceaccount.com" \
  --dead-letter-topic=interview-evaluation-dlq \
  --max-delivery-attempts=5
```

---

## Step 8 — Attach Cloud Armor + Global External HTTPS Load Balancer

> **Note:** Cloud Armor attaches to a Global External Application Load Balancer backend service, not directly to a `*.run.app` URL.

```bash
# Serverless NEG pointing to web-bff
gcloud compute network-endpoint-groups create web-bff-neg \
  --region="$REGION" \
  --network-endpoint-type=serverless \
  --cloud-run-service=web-bff

# Backend service + attach Cloud Armor security policy (from infra/terraform/main.tf or gcloud)
gcloud compute backend-services create web-bff-backend \
  --global \
  --load-balancing-scheme=EXTERNAL_MANAGED

gcloud compute backend-services add-backend web-bff-backend \
  --global \
  --network-endpoint-group=web-bff-neg \
  --network-endpoint-group-region="$REGION"

gcloud compute backend-services update web-bff-backend \
  --global \
  --security-policy="fde-interview-armor-prod"
```

Complete the Global Load Balancer by creating the URL map, Google-managed SSL certificate (for your domain), target HTTPS proxy, and forwarding rule, and enable **Cloud IAP** on `web-bff-backend` (or restrict `/admin` via corporate OIDC).

---

## Teardown (To Avoid Ongoing Charges After Testing)

```bash
gcloud run services delete web-bff orchestrator-service ingestion-service evaluator-service --region="$REGION" --quiet
gcloud sql instances delete "$SQL_INSTANCE" --quiet
gcloud artifacts repositories delete "$AR_REPO" --location="$REGION" --quiet
```
