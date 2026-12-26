"""Validate every catalogue query on the Spark SQL / Parquet warehouse."""
import os, sys, time, json
from pathlib import Path
base = r'D:\datasets\dw_tmp'
os.makedirs(base, exist_ok=True)
os.environ['TEMP'] = base
os.environ['TMP'] = base
os.environ['JAVA_HOME'] = r'D:\tools\amazon-etl\java\temurin-11.0.32.1\jdk-11.0.32.1+1-jre'
os.environ['PATH'] = os.path.join(os.environ['JAVA_HOME'], 'bin') + os.pathsep + os.environ['PATH']
os.environ['PYSPARK_PYTHON'] = sys.executable
os.environ['PYSPARK_DRIVER_PYTHON'] = sys.executable
os.environ['PYTHONIOENCODING'] = 'utf-8'
os.environ['HADOOP_HOME'] = r'D:\datasets\dw_hadoop'
os.environ['PATH'] = r'D:\datasets\dw_hadoop\bin' + os.pathsep + os.environ['PATH']

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dwlib.queries import QUERIES, normalise_params, spark_sql
from pyspark.sql import SparkSession

WH = os.environ.get('DW_PARQUET', r'D:\datasets\dw_parquet_v2\warehouse')
spark = (SparkSession.builder.master('local[4]').appName('dw-check')
         .config('spark.ui.enabled', 'false')
         .config('spark.ui.showConsoleProgress', 'false')
         .config('spark.driver.memory', '4g')
         .config('spark.sql.shuffle.partitions', '16')
         .config('spark.sql.session.timeZone', 'UTC')
         .config('spark.driver.extraJavaOptions', '-Dhadoop.home.dir=D:/datasets/dw_hadoop -Djava.library.path=D:/datasets/dw_hadoop/bin')
         .getOrCreate())
spark.sparkContext.setLogLevel('ERROR')
print('spark', spark.version, flush=True)
tables = ['dim_movie', 'dim_person', 'dim_genre', 'dim_product', 'dim_date', 'bridge_movie_genre', 'bridge_movie_person', 'bridge_product_movie', 'fact_review']
for t in tables:
    t0 = time.time()
    df = spark.read.parquet(os.path.join(WH, t))
    df.createOrReplaceTempView(t)
    print('loaded', t, df.count(), round(time.time() - t0, 1), flush=True)

only = sys.argv[1:] or None
for q in QUERIES:
    if only and q['id'] not in only:
        continue
    params = normalise_params(q, {})
    sql = spark_sql(q, params)
    t0 = time.perf_counter()
    try:
        rows = spark.sql(sql).collect()
        ms = (time.perf_counter() - t0) * 1000
        print(f"{q['id']} | rows={len(rows)} {ms:.0f}ms | {str([r.asDict() for r in rows[:2]])[:170]}", flush=True)
    except Exception as e:
        print(f"{q['id']} ERROR {type(e).__name__}: {str(e)[:400]}", flush=True)
spark.stop()

