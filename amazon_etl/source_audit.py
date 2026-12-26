"""Independent source-file census; intentionally does not use the ETL parser.

Counts line-anchored fields and block structure. Any malformed block is reported
and blocks certification. Sets hold IDs only, never full review text. This is an
independent population count, not an entity-matching quality estimate.
"""
from __future__ import annotations
from collections import Counter
import codecs
import gzip
import hashlib
import json
from pathlib import Path
import time
from .quality import BASELINE,write_json

EXPECTED_FIELDS = (
    b'product/productId', b'review/userId', b'review/profileName',
    b'review/helpfulness', b'review/score', b'review/time', b'review/summary', b'review/text',
)
MAX_MALFORMED_EXAMPLES = 100


def audit_source(path,output=None):
    path=Path(path)
    before=path.stat()
    started=time.monotonic()
    products=set();users=set()
    fields=Counter();bad=[];records=malformed=0
    in_record=False;seen=set();in_text=False;in_summary=False;in_profile=False
    record_errors=[];expected_index=0;record_last_line=0
    def record_error(reason):
        # Examples and per-record issues are bounded independently of input size.
        if len(record_errors)<12:record_errors.append(reason)
    def finish(line):
        nonlocal records,malformed
        if not in_record:return
        records+=1
        missing=[k.decode() for k in EXPECTED_FIELDS if k not in seen]
        if record_errors or missing:
            malformed+=1
            if len(bad)<MAX_MALFORMED_EXAMPLES:
                bad.append({'record':records,'end_line':line,'missing':missing,'issues':list(record_errors)})
    line_number=0
    pending_empty=False
    with gzip.open(path,'rb') as stream:
        for line_number,line in enumerate(stream,1):
            value=line[:-1] if line.endswith(b'\n') else line
            if value.endswith(b'\r') and line.endswith(b'\n'):value=value[:-1]
            if line_number==1 and value.startswith(codecs.BOM_UTF8):value=value[len(codecs.BOM_UTF8):]
            if value==b'':
                pending_empty=True
                continue
            is_new=value.startswith(b'product/productId:') and (not in_record or pending_empty)
            if is_new:
                if in_record:finish(record_last_line)
                in_record=True;seen=set();in_text=False;in_summary=False;in_profile=False
                record_errors=[];expected_index=0
            elif not in_record:
                # Nonblank preamble is malformed evidence, never silently ignored.
                in_record=True
                record_error('record_does_not_start_with_product_header')
            pending_empty=False
            record_last_line=line_number
            if in_text:continue
            if in_summary and not value.startswith(b'review/text:'):continue
            if in_profile and not any(value.startswith(field + b':') for field in EXPECTED_FIELDS):
                # Profile names are opaque source display strings; retain
                # embedded lines without mistaking them for new fields.
                continue
            if b':' not in value:
                record_error('unexpected_non_field_line_before_text')
                continue
            key,raw=value.split(b':',1)
            if key not in EXPECTED_FIELDS:
                record_error('unexpected_field:'+key.decode('ascii',errors='backslashreplace'))
                continue
            fields[key.decode('ascii',errors='backslashreplace')]+=1
            if key in seen:record_error('duplicate_field:'+key.decode())
            if expected_index>=len(EXPECTED_FIELDS) or key!=EXPECTED_FIELDS[expected_index]:
                record_error('out_of_order_field:'+key.decode())
            else:expected_index+=1
            seen.add(key)
            if raw.startswith(b' '):raw=raw[1:]
            if key==b'product/productId':products.add(raw)
            elif key==b'review/userId':users.add(raw)
            elif key==b'review/text':in_text=True;in_summary=False;in_profile=False
            elif key==b'review/summary':in_summary=True;in_profile=False
            elif key==b'review/profileName':in_profile=True
            elif key==b'review/helpfulness':in_profile=False
            if records and records%1000000==0 and key==b'product/productId':
                print(json.dumps({'event':'independent_census','records':records,'elapsed_s':round(time.monotonic()-started,1)}),flush=True)
        finish(record_last_line)
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('Source changed during independent audit')
    with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    counts={'reviews':records,'products':len(products),'users':len(users)}
    report={'method':'Independent streaming line-prefix/order and record-boundary census; does not import ETL record parser',
            'source':str(path.resolve()),'sha256':digest,'bytes':before.st_size,'gzip_crc_verified':True,
            'counts':counts,'field_counts':dict(fields),'malformed_blocks':malformed,'malformed_examples':bad,
            'malformed_example_limit':MAX_MALFORMED_EXAMPLES,
            'blank_product_ids':b'' in products,'blank_user_ids':b'' in users,
            'official_baseline':BASELINE,'official_baseline_matches':counts==BASELINE,
            'certification_ready':counts==BASELINE and malformed==0 and b'' not in products and b'' not in users,
            'elapsed_s':round(time.monotonic()-started,2)}
    if output:write_json(output,report)
    return report

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('source');p.add_argument('--output',required=True)
    args=p.parse_args();result=audit_source(args.source,args.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['certification_ready'] else 2)
