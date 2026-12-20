-- Output inventory. An artifact may have more than one registered path.
-- For new catalogues, local_path is relative to the catalogue project root
-- recorded in catalogue_path_settings, or starts with external:.
SELECT r.request_id, r.stage AS workflow, a.attempt_id, a.finished_at,
       o.role, f.artifact_id, f.sha256, f.raster_json, l.local_path, l.status AS location_status
FROM processing_requests AS r
JOIN processing_attempts AS a USING (request_id)
JOIN processing_outputs AS o USING (attempt_id)
JOIN processing_artifacts AS f USING (artifact_id)
LEFT JOIN processing_artifact_locations AS l USING (artifact_id)
WHERE a.status = 'succeeded'
ORDER BY a.finished_at, a.attempt_id, o.role;

-- Assessment history for each producing attempt.
SELECT request_id, attempt_id, assessment_id, assessed_at, outcome, reason,
       policy_version, policy_json, metrics_json
FROM scientific_qc_assessments
ORDER BY assessment_id;
