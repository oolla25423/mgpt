"""Summarize manually graded train-only A/B/C diagnostics. Never infer correctness from string equality."""
import json, argparse
from collections import Counter
from pathlib import Path

def read(path):
    out={}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():continue
        row=json.loads(line)
        key=(row['question_id'],row['variant'])
        if key in out:raise ValueError(f'Повтор {key}')
        out[key]=row
    return out

def summarize(folder):
    grades=read(folder/'grades_PRIVATE.jsonl')
    answers=read(folder/'answers_PRIVATE.jsonl')
    meta=json.loads((folder/'key_PRIVATE.json').read_text(encoding='utf-8'))
    mapping=meta['key']
    keys={(qid,letter) for qid in mapping for letter in 'ABC'}
    if not keys or keys!=set(grades) or keys!=set(answers):raise ValueError('Неполный комплект ID.')
    out={'all':Counter(),'complete':Counter(),'incomplete':Counter()}
    for qid,m in mapping.items():
        group='complete' if m['complete'] else 'incomplete'
        if set(m['variants'].values())!={'normal','short','reference'}:raise ValueError('Неверные варианты.')
        results={};critical={}
        for letter,name in m['variants'].items():
            grade=grades[qid,letter];answer=answers[qid,letter]
            if 'technical_error' in answer:continue
            if type(grade['correct'])!=bool or type(grade['critical'])!=bool:raise ValueError(f'Нужны true или false для {qid}, {letter}.')
            if grade['correct'] and (answer.get('missing_citation_ids') or grade['critical']):raise ValueError('Нельзя зачесть ответ с критической ошибкой или чужими ID.')
            results[name]=grade['correct'];critical[name]=grade['critical']
        for target in ('all',group):
            c=out[target]
            if len(results)<3:
                c['excluded_technical']+=1;continue
            c['paired_n']+=1
            for name in results:
                c[name+'_correct']+=int(results[name])
                c[name+'_critical']+=int(critical[name])
            for name in ('short','reference'):
                c[name+'_wins']+=int(results[name] and not results['normal'])
                c[name+'_losses']+=int(results['normal'] and not results[name])
                c[name+'_new_critical']+=int(critical[name] and not critical['normal'])
    return dict(train_run=meta['run'],omitted_rule=meta.get('omitted_rule'),summary=out,warning='Diagnostic sample, artificially balanced by context coverage. Not test quality.')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('folder',type=Path)
    print(json.dumps(summarize(p.parse_args().folder),ensure_ascii=False,indent=2))

