"""Детерминированное распределение готовых работ по подтверждённым окнам."""
from datetime import datetime
from .storage import check

def stamp(value):
    dt=datetime.fromisoformat(value)
    check(dt.tzinfo is not None, 'Укажите смещение времени, например +05:00')
    return dt

def setup(payload):
    work=payload['work']; slots=payload['slots']
    check(type(work) is list and type(slots) is list and 0<len(work)<=80 and len(slots)<=200,'До 80 работ и 200 окон')
    for rows in (work,slots):
        check(all(type(r['id']) is str and r['id'].strip() and type(r['subject']) is str and r['subject'].strip() for r in rows),'Нужны id и предмет')
        check(len({r['id'] for r in rows})==len(rows),'Повтор ID')
    now=stamp(payload['as_of'])
    for j in work:
        check(type(j.get('points',1)) is int and 1<=j.get('points',1)<=10000,'Баллы от 1 до 10000')
        stamp(j['deadline'])
    for s in slots:
        check(stamp(s['start'])<stamp(s['end']),'Проверьте границы интервала')
        check(type(s.get('capacity',2)) is int and 1<=s.get('capacity',2)<=50,'Неверная вместимость')
        check(s.get('confirmed') is True and type(s.get('source')) is str and s['source'].strip(),'Нужны подтверждение приёма и основание')
    def overlaps(a,b):
        return stamp(a['start'])<stamp(b['end']) and stamp(b['start'])<stamp(a['end'])
    blocked=payload.get('busy',[])
    for s in blocked:check(stamp(s['start'])<stamp(s['end']),'Неверное время занятости')
    available=[i for i,s in enumerate(slots) if stamp(s['start'])>=now and not any(overlaps(s,b) for b in blocked)]
    edges={(j,i) for i in available for j,t in enumerate(work) if slots[i]['subject']==t['subject']
           and stamp(slots[i]['end'])<=stamp(t['deadline'])
           and stamp(t.get('ready_at',payload['as_of']))<=stamp(slots[i]['start'])}
    conflicts={(i,k) for k in available for i in available if i<k and overlaps(slots[i],slots[k])}
    return work,slots,edges,conflicts

def verify(payload,selected):
    work,slots,edges,conflicts=setup(payload)
    check(all(p in edges for p in selected),'Недопустимое назначение')
    check(len({j for j,i in selected})==len(selected),'Повтор работы')
    chosen={i for j,i in selected}
    for i in chosen:check(sum(k==i for j,k in selected)<=slots[i].get('capacity',2),'Превышен лимит')
    check(not any(i in chosen and k in chosen for i,k in conflicts),'Пересечение окон')

def schedule(payload):
    work,slots,edges,conflicts=setup(payload)
    try:from ortools.sat.python import cp_model
    except ImportError:return small_schedule(payload)
    m=cp_model.CpModel()
    assign={(j,i):m.new_bool_var(f'x{j}_{i}') for j,i in sorted(edges)}
    visits=[m.new_bool_var('v'+str(i)) for i in range(len(slots))]
    for j in range(len(work)):m.add(sum(x for (t,_),x in assign.items() if t==j)<=1)
    for i,s in enumerate(slots):
        load=sum(x for (_,t),x in assign.items() if t==i)
        m.add(load<=visits[i]*s.get('capacity',2));m.add(load>=visits[i])
    for i,k in conflicts:m.add(visits[i]+visits[k]<=1)
    # Приоритет баллов, затем количества работ, затем меньшего числа визитов.
    value=sum((work[j].get('points',1)*(len(work)+1)+1)*x for (j,i),x in assign.items())
    m.maximize(value*(len(slots)+1)-sum(visits))
    solver=cp_model.CpSolver()
    solver.parameters.max_time_in_seconds=5
    solver.parameters.num_search_workers=1
    solver.parameters.random_seed=42
    status=solver.solve(m)
    check(status in (cp_model.OPTIMAL,cp_model.FEASIBLE),'План не получен. Статус '+solver.status_name(status))
    chosen=[k for k,x in assign.items() if solver.value(x)]
    verify(payload,chosen)
    order=sorted({i for j,i in chosen},key=lambda i:stamp(slots[i]['start']))
    return dict(status=solver.status_name(status),points=sum(work[j].get('points',1) for j,i in chosen),
        visits=[{**slots[i],'items':[work[j]['id'] for j,k in chosen if k==i]} for i in order],
        left=[w['id'] for j,w in enumerate(work) if j not in {k for k,i in chosen}])

def small_schedule(payload):
    """Exact fallback for tiny examples on a Python-only machine."""
    from math import prod
    from itertools import product
    work,slots,edges,conflicts=setup(payload)
    choices=[[None]+[(j,i) for i in range(len(slots)) if (j,i) in edges] for j in range(len(work))]
    check(prod(map(len,choices))<=250000,'Для большого плана установите planner-requirements.txt')
    best=None
    for row in product(*choices):
        selected=[x for x in row if x is not None]
        used={i for _,i in selected}
        if any(i in used and j in used for i,j in conflicts):continue
        if any(sum(k==i for _,k in selected)>slots[i].get('capacity',2) for i in used):continue
        score=(sum(work[j].get('points',1) for j,_ in selected),len(selected),-len(used))
        if best is None or score>best:best=score;solution=selected
    verify(payload,solution)
    order=sorted({i for _,i in solution},key=lambda i:stamp(slots[i]['start']))
    return dict(status='OPTIMAL',solver='bounded_enumeration',points=best[0],
        visits=[{**slots[i],'items':[work[j]['id'] for j,k in solution if k==i]} for i in order],
        left=[w['id'] for j,w in enumerate(work) if j not in {k for k,i in solution}])
