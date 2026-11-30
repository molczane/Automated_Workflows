-- 1. Compare the thresholds and count the processing attempts.
SELECT p.attempt_id,
       json_extract(r.normalized_json,'$.backend') AS backend,
       json_extract(r.normalized_json,'$.pair.reference') AS reference_day,
       json_extract(r.normalized_json,'$.pair.secondary') AS secondary_day,
       q.assessment_id,
       json_extract(q.policy_json,'$.minimum_coherence') AS minimum_coherence,
       json_extract(q.metrics_json,'$.valid_pixels') AS usable_pixels,
       q.outcome
FROM scientific_qc_assessments AS q
JOIN processing_attempts AS p ON p.attempt_id = q.attempt_id
JOIN processing_requests AS r ON r.request_id = p.request_id
WHERE r.stage = 'insar-pair-v1'
ORDER BY q.assessment_id;

-- 2. Inspect stage timings and which acquisition was reused.
SELECT p.attempt_id,
       json_extract(r.normalized_json,'$.pair.secondary') AS secondary_day,
       json_extract(j.value,'$.stage') AS stage,
       json_extract(j.value,'$.acquisition') AS acquisition,
       json_extract(j.value,'$.state') AS state,
       json_extract(j.value,'$.seconds') AS seconds,
       json_extract(j.value,'$.reused') AS reused_gslcs
FROM processing_attempts AS p
JOIN processing_requests AS r USING (request_id)
JOIN json_each(p.receipt_json,'$.stages') AS j
WHERE r.stage = 'insar-pair-v1' AND p.status = 'succeeded'
ORDER BY p.started_at, j.key;

-- 3. Diagnose the last failure and find its log.
SELECT p.attempt_id, p.stage, p.status, p.error_message, p.log_path
FROM processing_attempts AS p
JOIN processing_requests AS r USING (request_id)
WHERE r.stage = 'insar-pair-v1'
ORDER BY p.started_at DESC;

-- 4. Distinguish rerunning a completed request from reassessing it.
SELECT bo.operation, bo.started_at,
       json_extract(bo.result_json,'$.state') AS run_state,
       json_extract(bo.result_json,'$.attempt_id') AS attempt_id,
       json_extract(bo.settings_json,'$.policy.minimum_coherence') AS coherence_threshold
FROM batch_operations AS bo
JOIN batch_members AS bm USING (batch_id)
JOIN processing_requests AS r ON r.request_id = bm.request_id
WHERE r.stage = 'insar-pair-v1'
ORDER BY bo.started_at;
