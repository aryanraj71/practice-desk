# Deploying Practice Desk

The hosted prototype runs the Next.js web app, FastAPI API and worker from a single
Docker image. Only the web port is public. Requests to `/api/*` are proxied to the
API on the container's loopback interface.

## 1. Database

Use a managed PostgreSQL database, such as Neon. Create a dedicated application role with
`NOBYPASSRLS` as described in `deploy/neon-setup.sql`, and set `PD_DATABASE_URL` in the
hosting provider's secret environment. Production startup verifies that the role cannot
bypass row-level security.

## 2. Deploy on Render

Create a Docker web service linked to this public GitHub repository. Select the Free
instance type, the repository root as the build context, and `/api/health` as the health
check. The included Dockerfile builds the web app and starts the API and worker.

Set these environment variables in the service dashboard:

| Variable | Value |
|---|---|
| `PD_DATABASE_URL` | Secret connection string for the application role |
| `PD_DEMO_PASSWORD` | Secret temporary reviewer password |
| `PD_ENV` | `production` |
| `PD_STORAGE_BACKEND` | `postgres` |
| `PD_SEED_ON_START` | `true` |
| `PD_SEED_ARGS` | `--with-fixtures` |
| `PD_API_WORKERS` | `1` |
| `PD_WORKER_CONCURRENCY` | `1` |
| `PD_DB_POOL_SIZE` | `3` |
| `PD_FAULT_INJECTION` | `index:1` (only applies to filenames containing `__transient__`) |

Render supplies the public origin and port; `deploy/start.sh` uses `RENDER_EXTERNAL_URL`
when `PD_PUBLIC_BASE_URL` is unset. On another host, set `PD_PUBLIC_BASE_URL` to the
actual HTTPS origin and configure the advertised web port.

The first start applies migrations and seeds the fictional fixtures. Subsequent starts
preserve existing users and deduplicate uploads. If replacing an earlier demo password,
run `python -m app.seed --rotate-passwords` against that database using the new secret.

## 3. Persistence and resource limits

For this small prototype, `PD_STORAGE_BACKEND=postgres` keeps original files and rendered
page images in a row-level-secured table in the managed database. This avoids loss of
files when the free container sleeps or restarts. Monitor database storage usage and use
S3-compatible storage for larger deployments. To choose S3, configure a private bucket
and set `PD_STORAGE_BACKEND=s3`, `PD_S3_BUCKET`, `PD_S3_ENDPOINT_URL`, `PD_S3_REGION`,
`PD_S3_ACCESS_KEY_ID` and `PD_S3_SECRET_ACCESS_KEY`. Local storage remains available for development.

The free service can sleep when idle, so the initial request may take longer. A single API
worker and ingestion worker limit memory usage. Durable job leases allow interrupted jobs to
resume safely; prior Ready documents remain searchable. The reference production design is in
[HLD](HLD/README.md), including the plan for dedicated OCR workers and object storage.

## 4. Verify

```bash
curl https://<your-service>.onrender.com/api/health
python eval/run_eval.py --base-url https://<your-service>.onrender.com
```

The evaluation script reads `PD_DEMO_PASSWORD` from the environment or prompts for it.
Open the public application URL in a browser, sign in with the temporary reviewer credentials
and verify that the documents are Ready, citations open, and tenant restrictions work.
Share the demo password through the private submission form.

Optional model providers can be configured with `PD_LLM_BASE_URL`, `PD_LLM_API_KEY`,
`PD_LLM_MODEL` and `PD_LLM_VISION_MODEL`. With these unset, the same deterministic extraction
and retrieval pipeline used in the evaluation runs on the CPU.
