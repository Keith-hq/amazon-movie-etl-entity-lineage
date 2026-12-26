"""Transcribe an explicit user batch acceptance; never infer human consent.

The caller must supply the user's statement and a reviewer identifier. AI
originals remain immutable; uncertain and development rows acquire no labels.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amazon_etl.entities import evaluate_pairs


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apply_confirmation(row: dict, approval: dict) -> dict:
    """Record acceptance without changing pair identity or the AI snapshot."""
    if not approval.get('statement') or not approval.get('reviewer'):
        raise ValueError('Explicit user statement and reviewer are required')
    result = deepcopy(row)
    if row.get('label') is not None or row.get('annotation_origin') != 'unlabelled':
        raise ValueError('Input must be the unlabelled AI original')
    if row.get('evaluation_role') == 'development_example':
        return result
    ai = row.get('ai_review', {})
    proposed = ai.get('proposed_label')
    if proposed is None:
        result['batch_review_disposition'] = 'ai_uncertainty_retained_without_truth_label'
        return result
    if not isinstance(proposed, bool) or not ai.get('reason') or not ai.get('evidence'):
        raise ValueError('A determinate verdict must have a boolean and source evidence')
    result.update(
        label=proposed, annotation_origin='human',
        annotation_method='manual_evidence_review', human_review_confirmed=True,
        annotator=approval['reviewer'], annotated_at=approval['recorded_at'],
        annotation_time_basis='batch_acceptance_recording_time; per_pair_review_time_not_supplied',
        annotation_entry_method='agent_transcription_of_explicit_user_batch_acceptance',
        review_workflow='ai_assisted_human_review',
        review_confirmation_mode='explicit_batch_acceptance',
        review_status='human_approved_ai_suggestion', ai_agreement=True,
        human_approval_id=approval['approval_id'],
        human_approval_statement=approval['statement'],
        evidence=('用户声明已完成人工复核并批量采纳本轮明确 AI 初评；'
                  '由代理代录，不代表逐条在页面点击确认；证据与初评见 ai_review.evidence。'
                  '原始初评理由：' + ai['reason']),
    )
    return result


def write_json(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approval-text', required=True)
    parser.add_argument('--reviewer', required=True)
    args = parser.parse_args()
    if not args.approval_text.strip() or not args.reviewer.strip():
        parser.error('Consent and reviewer may not be empty')
    summary_path = ROOT / 'evaluation/ai_review/summary.json'
    summary = json.loads(summary_path.read_text(encoding='utf-8-sig'))
    stamp = datetime.now(timezone.utc)
    manifest_path = ROOT / 'reports/review/batch_approval.json'
    if manifest_path.exists():
        prior = json.loads(manifest_path.read_text(encoding='utf-8'))
        if (prior.get('statement') == args.approval_text
                and prior.get('ai_summary_sha256') == sha256(summary_path)
                and all(sha256(ROOT / v['file']) == v['sha256']
                        for v in prior.get('entities', {}).values())
                and len(prior.get('entities', {})) == 2):
            print(json.dumps({'already_completed': True, 'manifest': str(manifest_path)}, ensure_ascii=False))
            return
        raise ValueError('An earlier batch exists; inspect it before a new approval')
    approval = {
        'approval_id': 'user_batch_' + stamp.strftime('%Y%m%dT%H%M%S%fZ'),
        'recorded_at': stamp.isoformat(), 'reviewer': args.reviewer,
        'statement': args.approval_text, 'authorization_source': 'direct_user_message_in_current_conversation',
        'workflow': 'ai_assisted_human_review', 'confirmation_mode': 'explicit_batch_acceptance',
        'ai_summary_sha256': sha256(summary_path), 'entities': {},
        'blind_independent_evaluation': False, 'population_accuracy_certified': False,
        'held_out_status': summary['held_out_status'],
        'scope': 'User explicitly reported completing review and accepted AI first-pass verdicts. '
                 'Only determinate evaluation candidates receive labels. Development examples excluded; '
                 'uncertain pairs retain null labels. Consent is transcribed, not a per-pair UI event. '
                 'No new production/PDI verification or matcher tuning is implied.',
    }
    prepared = {}
    for kind in ('movie', 'person'):
        entry = summary['entities'][kind]
        source = ROOT / entry['file']
        if sha256(source) != entry['sha256']:
            raise ValueError(f'{kind}: AI source no longer matches the reviewed manifest')
        rows = [json.loads(line) for line in source.read_text(encoding='utf-8').splitlines() if line.strip()]
        prepared[kind] = [apply_confirmation(row, approval) for row in rows]
        if len(rows) != entry['total_pairs']:
            raise ValueError(f'{kind}: row count differs from the reviewed batch')
    backup = ROOT / 'evaluation/backups' / approval['approval_id']
    backup.mkdir(parents=True, exist_ok=False)
    approval['backup_directory'] = str(backup.relative_to(ROOT)).replace('\\', '/')
    for relative in ('evaluation/movie_pairs.jsonl', 'evaluation/person_pairs.jsonl',
                     'reports/evaluation_movie.json', 'reports/evaluation_person.json',
                     'reports/evaluation_report.md'):
        source = ROOT / relative
        if source.exists():
            target = backup / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    for kind, rows in prepared.items():
        path = ROOT / f'evaluation/{kind}_pairs.jsonl'
        staged = backup / (kind + '_approved.staged.jsonl')
        staged.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
        metrics = evaluate_pairs(staged, kind)
        expected = summary['entities'][kind]
        if (metrics['pairs'] != expected['ai_positive'] + expected['ai_negative']
                or metrics['pending_pairs'] != expected['ai_uncertain']
                or metrics['excluded_development_examples'] != expected['example_only']):
            raise ValueError(f'{kind}: unexpected approval count')
        prepared[kind] = (staged, path, metrics)
    for kind, (staged, path, metrics) in prepared.items():
        staged.replace(path)
        write_json(ROOT / f'reports/evaluation_{kind}.json', metrics)
        approval['entities'][kind] = {
            'file': str(path.relative_to(ROOT)).replace('\\', '/'), 'sha256': sha256(path),
            'ai_source_sha256': summary['entities'][kind]['sha256'],
            'positive_labels': summary['entities'][kind]['ai_positive'],
            'negative_labels': summary['entities'][kind]['ai_negative'], 'metrics': metrics,
        }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(manifest_path, approval)
    lines = [
        '# AI 初评后人工确认：本轮评价结果', '',
        '用户明确表示已完成人工复核、对初评无异议并完全接受，授权代理批量代录。',
        '确认原文：' + args.approval_text, '',
        '本报告是 AI 辅助、人工批量确认的样本评价。不是盲评，也不能外推为全量准确率；'
        '历史队列与规则开发集的独立性未获认证。保留原始 AI 结论、来源、哈希和授权记录。', '',
        '| 对象 | 已确认 | 正例 | 负例 | 仍存疑 | 排除开发实例 | Precision | Recall | F1 |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for kind, title in (('movie', '电影'), ('person', '人物')):
        item = approval['entities'][kind]
        m = item['metrics']
        percent = lambda x: f'{x:.2%}' if x is not None else '未定义'
        lines.append(f"| {title} | {m['pairs']} | {item['positive_labels']} | {item['negative_labels']} | "
                     f"{m['pending_pairs']} | {m['excluded_development_examples']} | "
                     f"{percent(m['precision'])} | {percent(m['recall'])} | {percent(m['f1'])} |")
    lines.extend(['', '## 混淆矩阵与错误', '',
                  '正类为同一实体；仅 auto_merge 记为预测正类，review 和 do_not_merge 记为负类。'
                  '分母只包含有布尔真值的确认样本；存疑项不当成负例。', ''])
    for kind in ('movie', 'person'):
        m = approval['entities'][kind]['metrics']
        lines.append(f"- {kind}: TP={m['tp']}，FP={m['fp']}，FN={m['fn']}，TN={m['tn']}；自动转待审率 {m['review_rate']:.2%}。")
        for error in m['errors']:
            lines.append(f"  - {error['pair_id']}: 预测 {error['predicted']}，人工确认 {error['label']}。")
    lines.extend(['', '## 追溯与待办', '',
                  '- `reports/review/batch_approval.json`：用户确认原文、批次时间、文件哈希和指标。',
                  '- `evaluation/movie_pairs.jsonl`、`evaluation/person_pairs.jsonl`：逐对正式记录。',
                  '- 旧标签和旧评价报告的完整备份：`' + approval['backup_directory'] + '`。',
                  '- AI 原件与初评摘要保持原样；其 human_labels_written=0 描述初评时点。',
                  '- 98 对证据不足条目继续保留空真值；49 对开发实例不计指标。',
                  '- 全量 PDI 验收状态独立记录，本次人工确认不代替 PDI 实机运行。', ''])
    (ROOT / 'reports/evaluation_report.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({'manifest': str(manifest_path), 'entities': approval['entities'],
                      'backup_directory': approval['backup_directory']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
