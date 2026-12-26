"""Record verified large-file locations and hashes without duplicating the corpus."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amazon_etl.quality import write_json


def fingerprint(path):
    path = Path(path).resolve()
    before = path.stat()
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('File changed during hashing: ' + str(path))
    return dict(path=str(path), bytes=after.st_size, sha256=digest, mtime_ns=after.st_mtime_ns)


def build(config):
    reports = Path(config['reports'])
    quality_path, verification_path = reports / 'quality.json', reports / 'verification.json'
    quality = json.loads(quality_path.read_text(encoding='utf-8-sig'))
    verification = json.loads(verification_path.read_text(encoding='utf-8-sig'))
    database = Path(config['db']).resolve()
    wal = Path(str(database) + '-wal')
    if not quality.get('raw_review_release_ready') or verification.get('passed') is not True:
        raise ValueError('Completed production quality and verification are required')
    if Path(quality.get('db', '')).resolve() != database:
        raise ValueError('Quality report belongs to a different database')
    generated = datetime.fromisoformat(quality['generated_at']).timestamp()
    if database.stat().st_mtime > generated or (wal.exists() and wal.stat().st_size):
        raise ValueError('Database changed after quality verification or contains uncheckpointed WAL')
    db_file = fingerprint(database)
    if wal.exists() and wal.stat().st_size:
        raise ValueError('WAL changed during database hashing')
    audit_file = fingerprint(config['source_audit'])
    if audit_file['sha256'] != quality['independent_source_audit']['sha256']:
        raise ValueError('Source audit changed after quality verification')
    source = fingerprint(config['source'])
    if len(quality['source_files']) != 1 or source['sha256'] != quality['source_files'][0]['sha256']:
        raise ValueError('Source bytes differ from certified source')
    if (database.stat().st_size, database.stat().st_mtime_ns) != (db_file['bytes'], db_file['mtime_ns']) or (wal.exists() and wal.stat().st_size):
        raise ValueError('Database changed while assembling the handoff')
    bundle=[]
    seen={source['path'],db_file['path']}
    candidates=[config.get('metadata'),config.get('ucsd_source'),*config.get('supplemental_evidence',[])]
    if config.get('data_root'):
        candidates.extend(str(Path(config['data_root'])/'raw'/name) for name in
            ('title.basics.tsv.gz','title.crew.tsv.gz','name.basics.tsv.gz','title.principals.tsv.gz'))
    for item in candidates:
        if not item:continue
        path=Path(item)
        if not path.is_absolute():path=ROOT/path
        path=path.resolve()
        if str(path) not in seen:
            bundle.append(fingerprint(path));seen.add(str(path))
    return dict(
        version='1.4.0', generated_at=datetime.now(timezone.utc).isoformat(),
        method='assignment_large_files_by_location_and_checksum',
        passed=True, immutable_snapshot=False,
        scope='Verified raw reviews, exact-duplicate mappings and structural lineage. Human-reviewed sample accuracy is reported separately; population entity accuracy is not certified.',
        project_root=str(ROOT),
        database=db_file, source=source, source_audit=audit_file,
        quality=fingerprint(quality_path), verification=fingerprint(verification_path),
        metadata_and_supplemental_sources=bundle,
        evidence_directories=[str(ROOT/'reports/real_evidence'),str(ROOT/'reports/catalog_evidence'),
                              str(ROOT/'evaluation/final_holdout'),str(reports/'acquisition')],
        historical_path_mapping={'C:/Users/34894/OneDrive/桌面/数据存储与管理':str(ROOT)},
        snapshot_directory=config.get('snapshots'),
        counts=quality['counts'], entity_accuracy_certified=False,
        requirements=['Stop all writers before copying or hashing the database.',
                      'Verify SHA256 and byte length after copying; this manifest does not freeze the live path.',
                      'Open a copy with mode=ro and keep the original raw gzip for reconstruction.'],
        recovery_powershell=[
            "Get-FileHash -LiteralPath '" + str(database) + "' -Algorithm SHA256",
            "Get-FileHash -LiteralPath '" + str(Path(config['source']).resolve()) + "' -Algorithm SHA256",
            '.\\.venv\\Scripts\\python.exe -m amazon_etl quality --db "' + str(database) + '" --output reports/recovered_quality.json --source-audit "' + str(Path(config['source_audit']).resolve()) + '" --require-full',
            'If the database is unavailable: preserve raw source files, set a NEW db path in config/local.json, then run .\\.venv\\Scripts\\python.exe -m amazon_etl run --config config/local.json',
        ]+([
            'For this acceptance corpus, retain the combined metadata input; the general run command alone does not replay supplemental identity evidence.',
            'powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/run_pdi.ps1 -Job J00 -PdiHome "D:/tools/amazon-etl/pdi/9.4.0.0-343/data-integration" -JavaHome "D:/tools/amazon-etl/java/temurin-11.0.32.1/jdk-11.0.32.1+1-jre" -ProjectRoot "'+str(ROOT)+'" -DbPath "D:/datasets/amazon-movie-etl-entity-lineage/recovered_NEW/warehouse.sqlite" -SourcePath "'+str(Path(config['source']).resolve())+'" -MetadataPath "'+str(Path(config['metadata']).resolve())+'" -SnapshotDir "D:/datasets/amazon-movie-etl-entity-lineage/recovered_NEW/snapshots" -ReportDir "reports/recovered_NEW" -CrawlLimit 3',
            'Use a new recovery directory. Before executing, verify every input hash and retain evidence directories and local snapshot paths listed above.'
        ] if config.get('metadata') else []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config/local.example.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/production/data_handoff.json')
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8-sig'))
    result = build(config)
    write_json(args.output, result)
    print(json.dumps(dict(output=str(args.output), passed=True, database_sha256=result['database']['sha256'])))


if __name__ == '__main__':
    main()
