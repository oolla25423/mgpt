"""Descriptive train slices and a time estimate. Never generate or reassign questions here."""
from collections import defaultdict, Counter
from . import storage as st

MISSING=('candidate_gap','ranking_gap','packing_gap','missing_trace')
FIX={
    'candidate_gap':'Сверить опоры, покрытие базы и выдачу каждой ветви до объединения.',
    'ranking_gap':'Проверить позиции после объединения и порядок перед упаковкой.',
    'packing_gap':'Проверить длину фрагментов, общих инструкций и бюджет контекста.',
    'missing_trace':'Восстановить журнал поиска.',
    'review':'Перепроверить эталон и исходные документы до смены параметров.',
    'complete':'Проверить применимость источников, вычисление, подсказку и ответ на том же контексте.',
    'other_action':'Проверить поведение при отказе, частичном ответе, конфликте или уточнении.'}


def analyze(rows,search):
    stages={r['id']:r['stage'] for r in search['details']}
    slices=defaultdict(list)
    problems=defaultdict(list)
    rules=defaultdict(Counter)
    for t in rows:
        k=t['id']
        g=t['grade']
        v=g['verdict']
        tag=(t['topic'],t['question_type'])
        slices[tag].append(v)
        for r in t['result'].get('routes',[]):
            rules[r['id']][v]+=1
        if v!='ошибка':
            continue
        stage='review' if g.get('cause') in ('данные','эталон') else stages.get(k,'other_action')
        problems[(*tag,stage,g.get('cause','другое'))].append(t)
    breakdown=[]
    for (topic,kind),items in sorted(slices.items()):
        n=len(items);good=items.count('верно');bad=items.count('ошибка')
        breakdown.append(dict(topic=topic,question_type=kind,n=n,correct=good,wrong=bad,disputed=n-good-bad,
                              accuracy=round(good/(good+bad),5) if good+bad else None))
    groups=[]
    for (topic,kind,stage,cause),items in problems.items():
        families=len({r['family'] for r in items})
        # Distinct family labels are a necessary screen, not proof of independence.
        groups.append(dict(topic=topic,question_type=kind,stage=stage,cause=cause,wrong=len(items),
                           total=len(slices[(topic,kind)]),families=families,critical=sum(bool(r['grade'].get('critical_error')) for r in items),
                           review_for_rule=stage in ('complete','other_action') and families>=2,
                           ids=[r['id'] for r in items],next_check=FIX[stage]))
    groups.sort(key=lambda g:(-g['critical'],-g['families'],-g['wrong'],g['topic'],g['question_type'],g['stage']))
    eligible=[g for g in groups if g['families']>=2 and g['stage']!='review']
    plan=dict(target_split='train',proposal_only=True,weak_share=0.7,other_share=0.3,
              topics=[dict(topic=g['topic'],question_type=g['question_type'],stage=g['stage']) for g in eligible[:10]],
              note='После проверки ошибок и исправления индекса, если нужно, выделите 70% новой партии на повторяющиеся проблемы и 30% на остальные навыки. Сохраняйте старые выборки. Проверяйте новые семьи и опоры до импорта.' if eligible else
                   'Пока нет повторяющихся ошибок двух разных семей в одном срезе. Проверьте отдельные случаи.')
    return dict(by_topic_type=breakdown,problems=groups,rules_used=rules,expansion=plan,
                rule_note='Совместная встречаемость с ошибкой не доказывает влияния правила. Сравните с отключённой подсказкой на тех же ID.')


def highlights(report):
    result=[]
    for g in report['problems'][:6]:
        item={k:g[k] for k in ('topic','question_type','stage','cause','wrong','total','families','critical')}
        if len(st.js(result+[item]))>2300:break
        result.append(item)
    return result


def estimate(rows,full_n,wait,reused,epochs):
    # Exclude incomplete samples instead of treating timeouts, gaps or reused scores as free.
    n=len(rows)
    local=sum(r['result']['seconds'] for r in rows)/n
    graded=n-reused
    times=wait.get('seconds',0)
    ok=graded>0 and wait.get('accepted',0)==graded and not wait.get('unmeasured')
    dot=times/graded if ok else None
    local_h=local*full_n/3600
    full_h=(local+dot)*full_n/3600 if ok else None
    return dict(observed_ids=n,full_train_ids=full_n,local_s_per_id=round(local,3),
                dot_s_per_fresh_id=round(dot,3) if ok else None,local_only_hours=round(local_h,3),
                one_full_epoch_hours=round(full_h,3) if ok else None,epochs=epochs,
                all_full_epochs_hours=round(full_h*epochs,3) if ok else None,
                scope='Ориентир без повторного использования оценок. Включает принятые пакеты и сверки. Исключает индексацию, перерывы, неудачные попытки, improve и независимый контроль.')
