-- Bind :movie_id, :person_id, :field_name, :product_id as required.
-- 1 All product editions of a work, with current source evidence.
SELECT DISTINCT p.product_id,p.classification,pm.relation_type,pm.match_status,s.url,s.snapshot_sha256
FROM current_product_movie pm JOIN product p USING(product_id)
JOIN source_record s USING(source_record_id)
WHERE pm.movie_id=:movie_id AND s.is_current=1;

-- 2 Director filmography. Preserve evidence; DISTINCT prevents multi-source inflation.
SELECT DISTINCT m.movie_id,m.title,mp.person_id,s.url,s.snapshot_sha256
FROM current_movie_person mp JOIN movie m USING(movie_id)
JOIN source_record s USING(source_record_id)
WHERE mp.person_id=:person_id AND mp.role='director' AND s.is_current=1;

-- 3 Missing/inferred release information. Never substitute first review for release.
SELECT movie_id,title,release_year,release_date,release_precision,quality_status
FROM movie WHERE release_year IS NULL OR quality_status='inferred';

-- 4 Field conflicts and selection rationale, including rejected candidates.
SELECT s.entity_id,s.field_name,s.decision,s.reason,a.raw_value,a.normalized_value,
       a.assertion_id,s.selected_assertion_id,r.url,r.snapshot_sha256
FROM field_selection s
JOIN field_assertion a ON a.entity_type=s.entity_type AND a.entity_id=s.entity_id AND a.field_name=s.field_name
JOIN source_record r ON r.source_record_id=a.source_record_id
WHERE s.entity_type='movie' AND s.entity_id=:movie_id AND s.field_name=:field_name AND s.is_current=1;

-- 5 Product scores: exact duplicates count once, raw comments remain queryable.
SELECT r.product_id,COUNT(*) logical_review_count,AVG(r.score) mean_score
FROM review r NOT INDEXED CROSS JOIN logical_review l
WHERE l.logical_review_id=r.logical_review_id AND r.source_review_id=l.canonical_source_review_id
GROUP BY r.product_id;

-- 6 Work scores: distinct accepted edition mappings only; collections excluded.
-- Similar cross-edition text remains distinct; no speculative cross-product deduplication.
WITH edition AS (
 SELECT DISTINCT pm.product_id,pm.movie_id FROM current_product_movie pm
 JOIN source_record s USING(source_record_id)
 JOIN product p USING(product_id)
 WHERE s.is_current=1 AND pm.relation_type='edition_of'
 AND pm.match_status='confirmed' AND p.classification='movie'
 AND NOT EXISTS(SELECT 1 FROM current_product_movie x JOIN source_record z USING(source_record_id)
                WHERE x.product_id=pm.product_id AND z.is_current=1 AND x.movie_id<>pm.movie_id)
)
SELECT e.movie_id,COUNT(*) logical_review_count,AVG(r.score) mean_score
FROM edition e JOIN logical_review l USING(product_id)
JOIN review r ON r.source_review_id=l.canonical_source_review_id
GROUP BY e.movie_id;

-- 7 Original review -> product -> candidate/confirmed works; missing mappings retained.
SELECT r.source_review_id,r.product_id,r.file_id,r.record_number,pm.movie_id,pm.match_status
FROM review r LEFT JOIN current_product_movie pm USING(product_id)
WHERE r.source_review_id=:source_review_id;
