-- Pipeline: worker liveness for /api/health and ops dashboards (global, holds no tenant data).
CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id     text PRIMARY KEY,
    hostname      text NOT NULL,
    pid           integer NOT NULL,
    started_at    timestamptz NOT NULL DEFAULT now(),
    last_beat_at  timestamptz NOT NULL DEFAULT now(),
    jobs_done     bigint NOT NULL DEFAULT 0,
    stopped_at    timestamptz NULL
);

-- lease recovery scans running jobs by heartbeat age
CREATE INDEX IF NOT EXISTS jobs_running_heartbeat_idx ON jobs(heartbeat_at) WHERE state = 'running';
