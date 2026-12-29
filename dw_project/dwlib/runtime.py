"""Runtime helpers shared by the benchmark runner and the web application."""
from __future__ import annotations

import os
import json
import sqlite3
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE_FILE = ROOT / 'data' / 'active_release.json'
RELEASE = json.loads(RELEASE_FILE.read_text(encoding='utf-8-sig')) if RELEASE_FILE.is_file() else {}
REL_DB = os.environ.get('DW_REL_DB', str(ROOT / RELEASE.get('relational', 'data/relational_v2/dw_relational.sqlite')))
PARQUET = os.environ.get('DW_PARQUET', str(ROOT / RELEASE.get('parquet', r'D:\datasets\dw_parquet_v2\warehouse')))
NEO4J_URI = os.environ.get('DW_NEO4J_URI', RELEASE.get('neo4j_uri', 'bolt://127.0.0.1:7687'))
ODS_DB = Path(os.environ.get('DW_ODS_DB', r'D:\datasets\amazon-movie-etl-entity-lineage\warehouse.sqlite'))
GOVERNANCE = ROOT / RELEASE.get('governance', 'data/governance')
BENCHMARKS = ROOT / RELEASE.get('benchmarks', 'data/benchmarks')
GRAPH_REPORT = ROOT / RELEASE.get('graph_report', 'data/graph_v2/load_report.json')
SPARK_TEMP_ROOT = ROOT / '.venv'
SPARK_TEMP = os.environ.get('DW_SPARK_TEMP', str(
    (SPARK_TEMP_ROOT if SPARK_TEMP_ROOT.is_dir() else Path(tempfile.gettempdir())) / '.spark-tmp'
))
WINDOWS_SPARK_HOME = Path(r'D:\datasets\dw_venv\Lib\site-packages\pyspark')
SPARK_ENV = {
    'TEMP': SPARK_TEMP, 'TMP': SPARK_TEMP,
    'JAVA_HOME': r'D:\tools\amazon-etl\java\temurin-11.0.32.1\jdk-11.0.32.1+1-jre',
    'HADOOP_HOME': r'D:\datasets\dw_hadoop',
}
TABLE_VIEWS = ['dim_movie', 'dim_person', 'dim_genre', 'dim_product', 'dim_date', 'bridge_movie_genre',
               'bridge_movie_person', 'bridge_product_movie', 'fact_review']
AUDIT_VIEWS = ['catalog_decision', 'catalog_review_coverage', 'audit_review_attribution', 'movie_release_evidence']


def prepare_env():
    for k, v in SPARK_ENV.items():
        os.environ[k] = v
    os.makedirs(SPARK_ENV['TEMP'], exist_ok=True)
    if os.name == 'nt' and WINDOWS_SPARK_HOME.is_dir():
        os.environ.setdefault('SPARK_HOME', str(WINDOWS_SPARK_HOME))
    os.environ['PATH'] = os.pathsep.join([
        os.path.join(SPARK_ENV['JAVA_HOME'], 'bin'),
        os.path.join(SPARK_ENV['HADOOP_HOME'], 'bin'),
        os.environ.get('PATH', ''),
    ])
    os.environ['PYSPARK_PYTHON'] = sys.executable
    os.environ['PYSPARK_DRIVER_PYTHON'] = sys.executable


def sqlite_connect():
    con = sqlite3.connect(Path(REL_DB).resolve().as_uri() + '?mode=ro', uri=True, check_same_thread=False)
    con.execute('PRAGMA temp_store=MEMORY')
    con.execute('PRAGMA cache_size=-200000')
    con.execute('PRAGMA mmap_size=1073741824')
    return con


def create_spark():
    prepare_env()
    from pyspark.sql import SparkSession
    spark = (SparkSession.builder.master('local[4]').appName('amazon-dw')
             .config('spark.ui.enabled', 'false')
             .config('spark.ui.showConsoleProgress', 'false')
             .config('spark.driver.memory', '4g')
             .config('spark.sql.shuffle.partitions', '16')
             .config('spark.sql.session.timeZone', 'UTC')
             .config('spark.driver.extraJavaOptions',
                     '-Dhadoop.home.dir=D:/datasets/dw_hadoop -Djava.library.path=D:/datasets/dw_hadoop/bin')
             .getOrCreate())
    spark.sparkContext.setLogLevel('ERROR')
    for table in TABLE_VIEWS:
        spark.read.parquet(os.path.join(PARQUET, table)).createOrReplaceTempView(table)
    for table in AUDIT_VIEWS:
        location = Path(PARQUET) / table
        if location.is_dir():
            spark.read.parquet(str(location)).createOrReplaceTempView(table)
    return spark


def neo4j_driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(NEO4J_URI, auth=None)


def _jsonable(value):
    if isinstance(value, Decimal):
        return float(value)
    return value


def run_sqlite(con, query: dict, params: dict):
    from dwlib.queries import normalise_params
    p = normalise_params(query, params)
    t0 = time.perf_counter()
    cur = con.execute(query['sqlite'], p)
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    ms = (time.perf_counter() - t0) * 1000
    return rows, ms


def run_spark(spark, query: dict, params: dict):
    from dwlib.queries import normalise_params, spark_sql
    p = normalise_params(query, params)
    sql = spark_sql(query, p)
    t0 = time.perf_counter()
    rows = [r.asDict(recursive=True) for r in spark.sql(sql).collect()]
    ms = (time.perf_counter() - t0) * 1000
    rows = [{k: _jsonable(v) for k, v in r.items()} for r in rows]
    return rows, ms


def run_neo4j(driver, query: dict, params: dict):
    from dwlib.queries import normalise_params
    p = normalise_params(query, params)
    t0 = time.perf_counter()
    with driver.session() as s:
        rows = [r.data() for r in s.run(query['cypher'], **p)]
    ms = (time.perf_counter() - t0) * 1000
    rows = [{k: _jsonable(v) for k, v in r.items()} for r in rows]
    return rows, ms


def canonical(rows):
    """Order-insensitive canonical form for cross-backend result comparison."""
    def norm(v):
        if isinstance(v, bool) or v is None:
            return v
        if isinstance(v, (int, float, Decimal)):
            f = float(v)
            return round(f, 3) if abs(f - round(f)) > 1e-9 else int(round(f))
        return str(v)
    return sorted(tuple(sorted((k, norm(v)) for k, v in row.items())) for row in rows)
