"""Отдельная модель малых задач. Визиты заданы группами взаимоисключающих событий."""
from itertools import product
from math import prod

def solve(remaining, slots):
    # Ключ slots = непересекающийся блок. Внутри блока разрешён максимум один предмет.
    options=[[('-',0)]+[(d,n) for d,cap in choices.items() for n in range(1,cap+1)]
             for choices in slots.values()]
    if prod(map(len,options))>2_000_000:
        raise ValueError('Слишком много вариантов для учебного перебора')
    best=None
    plans=[]
    for row in product(*options):
        counts={d:0 for d in remaining}
        for d,n in row:
            if n: counts[d]+=n
        if any(counts[d]>remaining[d] for d in remaining):continue
        loads=[n for d,n in row]
        score=(sum(loads),-max(loads,default=0),-sum(n*n for n in loads))
        if best is None or score>best:
            best=score
            plans=[]
        if score==best:plans.append(dict(zip(slots,row)))
    return (best[0],-best[1],-best[2]),plans

if __name__=='__main__':
    cases=[
        ({'ММ':4,'1С':3},{'Пн':{'ММ':2},'Вт':{'ММ':2,'1С':2},'Ср':{'ММ':2},'Чт':{'ММ':2},'Пт':{'1С':2}},'1С',(7,2,11)),
        ({'ММ':1,'1С':4},{'Вт':{'ММ':2,'1С':2},'Ср':{'1С':2},'Пт':{'1С':2}},'ММ',(5,2,9))]
    for needs,slots,subject,target in cases:
        stats,plans=solve(needs,slots)
        assert stats==target and all(p['Вт'][0]==subject for p in plans)
        print('Результат, пик, сумма квадратов',stats,'равноценных распределений',len(plans))
        print('Один из планов',plans[0])
