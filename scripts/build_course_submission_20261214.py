"""Build a new four-section course submission without overwriting earlier work."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = ROOT / 'delivery' / '2451914-黄奇'
REPORT = ROOT / 'reports' / 'assignment_completion_20261214' / 'Amazon电影评论ETL项目报告.docx'
DEFAULT_OUTPUT = ROOT / 'delivery' / '2451914-黄奇_课程提交_20261214'


def digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def copy_file(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def build(output: Path, report: Path) -> None:
    output = output.resolve()
    archive = output.with_suffix('.zip')
    if output.exists() or archive.exists():
        raise FileExistsError(f'Output already exists: {output} or {archive}')
    if not PREVIOUS.is_dir() or not report.is_file():
        raise FileNotFoundError('Previous course package or reviewed project report is missing')
    output.mkdir(parents=True)

    for name in ('完整实现', '数据与证据'):
        shutil.copytree(PREVIOUS / name, output / name,
                        ignore=shutil.ignore_patterns('__pycache__', '.pytest_cache', '*.pyc'))
    project = output / '完整实现'
    evidence = output / '数据与证据'
    instructions = output / '演示与复现说明'
    instructions.mkdir()
    report_dir = output / '项目报告'
    report_dir.mkdir()
    copy_file(report, report_dir / 'Amazon电影评论ETL项目报告.docx')

    # Keep the sample paths expected by the existing CLI and tests.
    shutil.copytree(evidence / 'data' / 'fixtures', project / 'data' / 'fixtures')
    shutil.copytree(evidence / 'evaluation', project / 'evaluation')

    for name in (
        'audit_scrapling_ucsd.py', 'audit_ucsd_2023.py',
        'build_ucsd2023_existing_work_credits.py', 'build_ucsd2023_supplement.py',
        'download_ucsd2023.ps1', 'match_ucsd2023_imdb.py',
        'reconcile_scrapling_inventory.py', 'prepare_delivery_reproduction.py',
        'build_imdb_credit_supplement.py', 'query_supplemented_cast.py',
    ):
        copy_file(ROOT / 'scripts' / name, project / 'scripts' / name)
    copy_file(ROOT / 'tests' / 'test_ucsd2023_supplement.py', project / 'tests' / 'test_ucsd2023_supplement.py')
    copy_file(ROOT / 'tests' / 'test_query_supplemented_cast.py', project / 'tests' / 'test_query_supplemented_cast.py')

    for directory in ('acquisition_20261214', 'scrapling_20261214'):
        shutil.copytree(ROOT / 'reports' / directory, evidence / 'reports' / directory)
    new_source = ROOT / 'reports' / 'ucsd2023_20261214'
    new_destination = evidence / 'reports' / 'ucsd2023_20261214'
    new_destination.mkdir()
    for source in new_source.iterdir():
        if source.is_file() and source.suffix in ('.json', '.jsonl'):
            copy_file(source, new_destination / source.name)
    copy_file(new_source / 'imdb_credit_supplement.sqlite', new_destination / 'imdb_credit_supplement.sqlite')
    copy_file(new_source / '演员联合查询说明.md', new_destination / '演员联合查询说明.md')
    source_manifest = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV_2023.jsonl.gz.manifest.json')
    copy_file(source_manifest, new_destination / source_manifest.name)

    for relative in ('reports/review/batch_approval.json', 'reports/evaluation_report.md',
                     'reports/evaluation_movie.json', 'reports/evaluation_person.json'):
        copy_file(ROOT / relative, evidence / relative)
    for filename in ('assignment_extracted.txt', 'PDI验收说明.md', 'evaluation-README.md'):
        copy_file(PREVIOUS / '演示与复现说明' / filename, instructions / filename)

    guide = '''# 课程作业提交与复现说明

四个目录分别为项目报告、完整实现、数据与证据、演示与复现说明。
完整实现/data/fixtures 含固定合成验收样本，完整实现/evaluation 含评价集。

## 离线运行

在 Windows PowerShell 中进入解压后的“完整实现”目录，使用 Python 3.11 或更高版本：

```powershell
python -m venv .venv
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.lock.txt
.\\.venv\\Scripts\\python.exe -m amazon_etl demo --output reports/offline
.\\.venv\\Scripts\\python.exe -m amazon_etl evaluate --input evaluation/final_holdout/movie_pairs.jsonl --entity-type movie
.\\.venv\\Scripts\\python.exe -m amazon_etl evaluate --input evaluation/final_holdout/person_pairs.jsonl --entity-type person
.\\.venv\\Scripts\\python.exe pdi/validate_artifacts.py
```

demo 使用合成数据，生成独立 SQLite 数据库，验证中断恢复、幂等和字段血缘。评价集中的人工确认方式、样本来源及局限见 evaluation/final_holdout/README.md。
PDI 结构检查只检查作业文件，完整运行需要安装 PDI 和 Java，并按 pdi/manifest.json 配置。历史 PDI 实际运行日志位于数据与证据/reports/closure_20261107/。

## 数据和来源

完整评论、生产数据库、2023 源文件及补充库的保存位置、字节数、SHA-256 和恢复命令见 LARGE_DATA.json。文件路径是原运行机器的路径，在其他机器复现时需要修改完整实现/config 中的配置。
2023 元数据和 IMDb 产生的匹配结果位于数据与证据/reports/ucsd2023_20261214/，包括 2023 来源摘要、匹配记录和作品候选。
parent_asin 与历史 ASIN 的相等关系是候选关联。作品候选尚需核实商品版本身份，不能直接计入已确认作品覆盖率。
已确认作品的独立演员补充库及来源位于同一证据目录。按 IMDb 作品编号联合查询时，请在完整实现目录运行：

```powershell
.\\.venv\\Scripts\\python.exe scripts/query_supplemented_cast.py --imdb-id tt0046095 --db 'D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite' --supplement '../数据与证据/reports/ucsd2023_20261214/imdb_credit_supplement.sqlite'
```

`--db` 路径需要指向已核验的原验收数据库。结果中的原库记录和补充库证据分别列示，补充库尚未并入原 PDI 生产运行。
最新全量商品采集清单位于数据与证据/reports/acquisition_20261214/，对应的响应和 robots 证据位于数据与证据/reports/scrapling_20261214/。
执行全量作业前，按 LARGE_DATA.json 核验输入文件，使用新的数据库路径并结合 sql/queries.sql 执行查询。若在其他机器重新生成 2023 补充库，需先将数据与证据/reports/ucsd2023_20261214/ 复制到完整实现/reports/ 下，并调整 audit_ucsd_2023.py 的 SOURCE、DATABASE 和 download_ucsd2023.ps1 的 $output。新生成的 summary.json 应记录当前文件的真实路径。大文件及第三方数据的获取和分享须遵守对应来源的条件。

## 文件校验

FILE_MANIFEST.json 包含包内文件的字节数和 SHA-256。人工确认记录保存在数据与证据/reports/closure_20261107/evaluation/approval.json 和数据与证据/reports/review/batch_approval.json。
'''
    (instructions / 'README.md').write_text(guide, encoding='utf-8', newline='\n')

    handoff_path = ROOT / 'reports' / 'closure_20261107' / 'production' / 'data_handoff.json'
    handoff = json.loads(handoff_path.read_text(encoding='utf-8'))
    supplement = json.loads((new_source / 'supplement_summary.json').read_text(encoding='utf-8'))
    source_2023 = json.loads((new_source / 'summary.json').read_text(encoding='utf-8'))
    large_data = {
        'note': 'The paths and hashes below describe files on the original machine. The prior production handoff was recorded in November and does not freeze its source files.',
        'production_handoff': handoff,
        'ucsd2023_source': {key: source_2023[key] for key in ('source_url', 'source_path', 'source_bytes', 'source_sha256', 'download_manifest')},
        'ucsd2023_supplement': {key: supplement[key] for key in ('output', 'output_sha256', 'bytes', 'query_example')},
        'recovery': [
            'The downloader scripts/download_ucsd2023.ps1 contains a fixed output path; update $output if needed, then run it in PowerShell and verify the SHA-256.',
            'scripts/audit_ucsd_2023.py contains fixed SOURCE and DATABASE paths; adjust them to the verified source and inventory database, then run the script from the project root.',
            'Run scripts/build_ucsd2023_supplement.py with --audit-dir pointing to the scan output, --inventory-db to the inventory database, and --output to a new supplement path.',
            'The production database and source archive recovery commands appear in production_handoff.recovery_powershell.',
        ],
    }
    (instructions / 'LARGE_DATA.json').write_text(json.dumps(large_data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')

    files = []
    for path in sorted(output.rglob('*')):
        if path.is_file():
            files.append({'path': path.relative_to(output).as_posix(), 'bytes': path.stat().st_size, 'sha256': digest(path)})
    manifest = {'created_at': datetime.now(timezone.utc).isoformat(), 'files': files}
    manifest_path = instructions / 'FILE_MANIFEST.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    (instructions / 'FILE_MANIFEST.sha256').write_text(digest(manifest_path) + '  FILE_MANIFEST.json\n', encoding='ascii', newline='\n')
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
        for path in sorted(output.rglob('*')):
            if path.is_file():
                zipped.write(path, path.relative_to(output.parent).as_posix())
    print(json.dumps({'output': str(output), 'archive': str(archive), 'archive_bytes': archive.stat().st_size,
                      'archive_sha256': digest(archive), 'files': len(files) + 2}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--report', type=Path, default=REPORT)
    args = parser.parse_args()
    build(args.output, args.report.resolve())


if __name__ == '__main__':
    main()
