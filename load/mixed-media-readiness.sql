WITH events(id, label) AS (
    VALUES (:'event_a'::bigint, 'A'), (:'event_b'::bigint, 'B')
), media AS (
    SELECT f.id::text AS id, e.label AS event, f.kind AS type,
        r.confirmed_at AT TIME ZONE 'America/Sao_Paulo' AS "confirmedAt",
        CASE WHEN f.validation_state <> 'valid' OR f.confirmed_at IS DISTINCT FROM r.confirmed_at THEN 'invalid'
            WHEN f.processing_state = 'available' THEN 'ready'
            WHEN f.processing_state = 'failed' THEN 'failed'
            ELSE 'pending'
        END AS state,
        CASE WHEN current_setting('track_commit_timestamp') = 'on'
            AND f.processing_state = 'available' AND j.state = 'completed' AND j.xmin = f.xmin
            AND variants.verified_count = CASE WHEN f.kind = 'photo' THEN 2 ELSE 1 END
            THEN pg_xact_commit_timestamp(f.xmin)
        END AS "readyCommitAt"
    FROM events e
    JOIN scrapbook.records r ON r.records_events_id = e.id AND r.state = 'confirmed'
    JOIN scrapbook.files f ON f.files_records_id = r.id
    LEFT JOIN scrapbook.processing_jobs j ON j.processing_jobs_files_id = f.id AND j.profile_version = f.profile_version
        AND j.kind = CASE WHEN f.kind = 'photo' THEN 'photo_prepare' ELSE 'av_transcode' END
    LEFT JOIN LATERAL (
        SELECT count(DISTINCT v.kind) AS verified_count
        FROM scrapbook.file_variants v
        JOIN scrapbook.storage_objects o ON o.id = v.file_variants_storage_objects_id
            AND o.storage_objects_files_id = f.id AND o.kind = 'derived' AND o.state = 'stored'
        JOIN scrapbook.processing_attempts a ON a.id = o.storage_objects_processing_attempts_id
            AND a.processing_attempts_files_id = f.id AND a.processing_attempts_processing_jobs_id = j.id
            AND a.state = 'succeeded'
        WHERE v.file_variants_files_id = f.id AND v.profile_version = f.profile_version AND v.state = 'ready'
            AND v.xmin = f.xmin AND o.xmin = f.xmin AND a.xmin = f.xmin
            AND ((f.kind = 'photo' AND v.kind IN ('image', 'thumbnail')) OR (f.kind <> 'photo' AND v.kind = 'playback'))
    ) variants ON f.processing_state = 'available'
)
SELECT json_build_object(
    'timingSource', CASE WHEN current_setting('track_commit_timestamp') = 'on' THEN 'postgres-commit-timestamp' END,
    'observedAt', statement_timestamp(),
    'media', COALESCE((SELECT json_agg(media ORDER BY media.id) FROM media), '[]'::json)
);
