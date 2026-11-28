BEGIN;

INSERT INTO scrapbook.consent_notices (code, body, body_hash, effective_at)
VALUES ('fixture-gallery', 'Termo sintético da galeria', decode(repeat('11', 32), 'hex'), CURRENT_TIMESTAMP)
ON CONFLICT (code) DO NOTHING;

INSERT INTO scrapbook.records (
    records_events_id, records_consent_notices_id, category, format, sender_name, message,
    expected_file_count, consented_at, submitted_at, received_at, confirmed_at, state
)
SELECT :'event_id'::bigint, n.id, 'testimonial', 'text', 'Remetente ' || sample.n, 'Depoimento sintético ' || sample.n,
    0, timestamp '2027-12-28 15:00:00', timestamp '2027-12-28 15:00:00',
    timestamp '2027-12-28 16:00:00' + ((sample.n - 1) / 3) * interval '1 microsecond',
    timestamp '2027-12-28 16:01:00', 'confirmed'
FROM scrapbook.consent_notices n CROSS JOIN generate_series(1, 9) sample(n)
WHERE n.code = 'fixture-gallery'
ORDER BY sample.n;

INSERT INTO scrapbook.records (
    records_events_id, records_consent_notices_id, category, format, sender_name, caption,
    expected_file_count, consented_at, submitted_at, received_at, confirmed_at, state
)
SELECT :'event_id'::bigint, n.id, 'moment', 'photo', 'Remetente do conjunto', 'Legenda do conjunto',
    4, timestamp '2027-12-28 15:00:00', timestamp '2027-12-28 15:00:00',
    timestamp '2027-12-28 16:00:01', timestamp '2027-12-28 16:01:01', 'confirmed'
FROM scrapbook.consent_notices n WHERE n.code = 'fixture-gallery';

INSERT INTO scrapbook.records (
    records_events_id, records_consent_notices_id, category, format, sender_name, message,
    expected_file_count, consented_at, submitted_at, state, rejection_code
)
SELECT :'event_id'::bigint, n.id, 'testimonial', 'text', 'Remetente rejeitado', 'Texto rejeitado',
    0, timestamp '2027-12-28 15:00:00', timestamp '2027-12-28 15:00:00', 'rejected', 'FIXTURE_REJECTED'
FROM scrapbook.consent_notices n WHERE n.code = 'fixture-gallery';

INSERT INTO scrapbook.files (
    files_records_id, position, client_key, kind, declared_type, declared_size, actual_size,
    media_type, container, width, height, sha256, validation_state, processing_state, profile_version,
    received_at, validated_at, confirmed_at
)
SELECT r.id, sample.position, gen_random_uuid(), 'photo', 'image/jpeg', 300, 300,
    'image/jpeg', 'jpeg', 32, 32, decode(repeat('22', 32), 'hex'), 'valid',
    CASE sample.position WHEN 2 THEN 'processing' WHEN 3 THEN 'failed' ELSE 'available' END,
    CASE sample.position WHEN 4 THEN 2 ELSE 1 END, r.received_at, CURRENT_TIMESTAMP, r.confirmed_at
FROM scrapbook.records r CROSS JOIN generate_series(1, 4) sample(position)
WHERE r.records_events_id = :'event_id'::bigint AND r.category = 'moment';

WITH photos AS (
    SELECT f.id, gen_random_uuid() AS request_key
    FROM scrapbook.files f JOIN scrapbook.records r ON r.id = f.files_records_id
    WHERE r.records_events_id = :'event_id'::bigint AND f.position IN (1, 4)
), jobs AS (
    INSERT INTO scrapbook.processing_jobs (
        processing_jobs_files_id, kind, profile_version, profile, state, attempt_count, next_attempt_at, completed_at
    )
    SELECT id, 'photo_prepare', 1, '{}'::jsonb, 'completed', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP FROM photos
    RETURNING id, processing_jobs_files_id
), attempts AS (
    INSERT INTO scrapbook.processing_attempts (
        processing_attempts_processing_jobs_id, processing_attempts_files_id, number, request_key,
        provider, output_prefix, state, started_at, finished_at
    )
    SELECT job.id, job.processing_jobs_files_id, 1, photo.request_key, 'local',
        'submissions/derived/' || photo.id || '/' || replace(photo.request_key::text, '-', '') || '/',
        'succeeded', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
    FROM jobs job JOIN photos photo ON photo.id = job.processing_jobs_files_id
    RETURNING id, processing_attempts_files_id, output_prefix
), objects AS (
    INSERT INTO scrapbook.storage_objects (
        storage_objects_files_id, storage_objects_processing_attempts_id, kind, state, bucket, object_key,
        version_id, size, sha256, last_modified_at, observed_at, stored_at
    )
    SELECT a.processing_attempts_files_id, a.id, 'derived', 'stored', 'fixture-gallery-bucket',
        a.output_prefix || v.kind || '.jpg',
        'fixture-gallery-version', 300, decode(repeat('22', 32), 'hex'), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
    FROM attempts a CROSS JOIN (VALUES ('image'), ('thumbnail')) v(kind)
    RETURNING id, storage_objects_files_id, object_key
)
INSERT INTO scrapbook.file_variants (
    file_variants_files_id, file_variants_storage_objects_id, kind, profile_version, state,
    media_type, container, width, height, location_removed, ready_at
)
SELECT storage_objects_files_id, id, CASE WHEN object_key LIKE '%/image.jpg' THEN 'image' ELSE 'thumbnail' END,
    1, 'ready', 'image/jpeg', 'jpeg', 32, 32, TRUE, CURRENT_TIMESTAMP
FROM objects;

INSERT INTO scrapbook.records (
    records_events_id, records_consent_notices_id, category, format, sender_name, message,
    expected_file_count, consented_at, submitted_at, received_at, confirmed_at, state
)
SELECT :'event_id'::bigint, n.id, 'testimonial', 'text', 'Remetente da carga', 'Depoimento sintético da carga',
    0, timestamp '2027-12-28 15:00:00', timestamp '2027-12-28 15:00:00',
    timestamp '2027-12-28 16:10:00' + sample.n * interval '1 second', timestamp '2027-12-28 16:30:00', 'confirmed'
FROM scrapbook.consent_notices n CROSS JOIN generate_series(1, :'extra'::integer) sample(n)
WHERE n.code = 'fixture-gallery';

SELECT CASE WHEN r.format = 'text' THEN 'text-' || r.id ELSE 'file-' || f.id END
FROM scrapbook.records r LEFT JOIN scrapbook.files f ON f.files_records_id = r.id
WHERE r.records_events_id = :'event_id'::bigint AND r.confirmed_at IS NOT NULL
ORDER BY r.received_at, r.id, f.position;

COMMIT;
