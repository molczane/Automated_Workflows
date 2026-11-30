CREATE TABLE IF NOT EXISTS live_workflows (
 workflow_id TEXT PRIMARY KEY NOT NULL,
 started_at TEXT NOT NULL,
 batch_id TEXT REFERENCES batches(batch_id),
 config_json TEXT NOT NULL CHECK(json_valid(config_json)),
 resolved_config_json TEXT NOT NULL CHECK(json_valid(resolved_config_json))
);
CREATE INDEX IF NOT EXISTS live_workflow_batch ON live_workflows(batch_id);

CREATE TABLE IF NOT EXISTS live_workflow_events (
 event_id TEXT PRIMARY KEY NOT NULL,
 workflow_id TEXT NOT NULL REFERENCES live_workflows(workflow_id),
 recorded_at TEXT NOT NULL,
 stage TEXT NOT NULL,
 evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json))
);
CREATE INDEX IF NOT EXISTS live_workflow_event_history ON live_workflow_events(workflow_id, recorded_at);

CREATE TABLE IF NOT EXISTS batch_operations (
 operation_id TEXT PRIMARY KEY NOT NULL,
 batch_id TEXT NOT NULL REFERENCES batches(batch_id),
 workflow_id TEXT REFERENCES live_workflows(workflow_id),
 operation TEXT NOT NULL CHECK(operation IN ('run','assess')),
 started_at TEXT NOT NULL,
 settings_json TEXT NOT NULL CHECK(json_valid(settings_json)),
 finished_at TEXT,
 result_json TEXT CHECK(result_json IS NULL OR json_valid(result_json)),
 CHECK((finished_at IS NULL) = (result_json IS NULL))
);
CREATE INDEX IF NOT EXISTS batch_operation_history ON batch_operations(batch_id, started_at);
