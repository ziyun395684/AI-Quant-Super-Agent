-- Local synthetic fixture only; not a production migration.
CREATE TABLE synthetic_project_progress (
    project_key TEXT PRIMARY KEY NOT NULL,
    completed_tasks INTEGER NOT NULL CHECK(completed_tasks >= 0),
    total_tasks INTEGER NOT NULL CHECK(total_tasks >= completed_tasks)
) STRICT;

CREATE TABLE synthetic_project_progress_grant (
    project_key TEXT NOT NULL REFERENCES synthetic_project_progress(project_key),
    subject_id TEXT NOT NULL,
    credential_id TEXT NOT NULL,
    expires_at INTEGER NOT NULL CHECK(expires_at > 0),
    revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0, 1)),
    PRIMARY KEY (project_key, subject_id, credential_id)
) STRICT;
