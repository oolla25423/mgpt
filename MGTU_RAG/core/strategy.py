"""Настройки эксперимента. Данные не выполняются как код."""
from .storage import check, h, js, norm, Path
import math, re, unicodedata

DEFAULTS = dict(lex_k=20, dense_k=20, lex_weight=1.0, dense_weight=1.0,
                rrf_k=60, context_k=5, group_ids=True, patterns=False, examples=0,
                rerank='none', query_prefix=None, temperature=0.0, top_p=0.9,
                top_k=40, seed=42, max_tokens=460, embed_batch=24, dense_window=0, dense_overlap=0,
                rule_mode="off", rule_threshold=0.65, compare_mode="single", disabled_rule="")
RANGES = dict(lex_k=(0,300), dense_k=(0,300), lex_weight=(0,20),
              dense_weight=(0,20), rrf_k=(1,500), context_k=(1,20),
              examples=(0,3), temperature=(0,2), top_p=(0.001,1),
              top_k=(1,500), seed=(0,2147483647), max_tokens=(64,2048), embed_batch=(1,64), dense_window=(0,4000), dense_overlap=(0,1300), rule_threshold=(0,1))

def options(values=None):
    if values is None: values={}
    check(type(values) is dict and not set(values)-set(DEFAULTS),'Неизвестный параметр эксперимента')
    cfg={**DEFAULTS,**values}
    for k,(lo,hi) in RANGES.items():
        v=cfg[k]
        ok=type(v) is int or (type(DEFAULTS[k]) is float and type(v) is float)
        check(ok and lo<=v<=hi and math.isfinite(v),f'{k} вне диапазона {lo}…{hi}')
    for k in ('patterns','group_ids'): check(type(cfg[k]) is bool,k+' должен быть boolean')
    check(cfg['rerank'] in ('none','coverage'),'rerank: none или coverage')
    from .routing4 import RULES
    check(cfg['disabled_rule'] in ('',*(row[0] for row in RULES)),'Неизвестный ID отключаемой инструкции')
    check(cfg['compare_mode'] in ('single','split'),'compare_mode должен быть single либо split')
    check(cfg['rule_mode'] in ('off','tags','semantic'),'rule_mode: off, tags или semantic')
    check(cfg['rule_mode']=='off' or not (cfg['patterns'] or cfg['examples']),'Используйте либо маршрутизацию, либо прежние подсказки')
    x=cfg['query_prefix']
    check(x is None or (type(x) is str and len(x)<=320),'Проверьте query_prefix')
    check(not cfg['dense_window'] or cfg['dense_window']>=160,'Окно должно быть 0 или от 160 знаков')
    check(cfg['dense_overlap']<=cfg['dense_window']//3,'Перекрытие не больше трети окна')
    return cfg

def revision():
    return h(js({p.name:h(p.read_bytes()) for p in [*Path(__file__).parent.glob('*.py'), Path(__file__).parents[1]/'cycle.py'] if p.exists()}))

GROUP=re.compile(r'(?<![а-яa-z0-9])([а-я]{2,9})[\s_\-‐‑–—−]*(\d{2})[\s_\-‐‑–—−]+(\d{1,2})(?!\w)',re.I)
def groups(text):
    return {'-'.join(t) for t in GROUP.findall(unicodedata.normalize("NFKC",text).casefold())}
def canonical(text):
    return GROUP.sub(lambda m:'-'.join(m.groups()), unicodedata.normalize("NFKC",text).casefold())

# Учебные примеры созданы независимо от всех выборок. Никаких реальных фактов вуза.
BANK=[
 (('расписан','перен','консульта','когда','дат','отмен'), 'Сверь адресата и дату действия. Явный перенос заменяет старое время только для указанной группы.',
  'В вымышленном клубе А и Б встречаются в понедельник. Сообщение перенесло только А на среду. Для Б остаётся понедельник.'),
 (('скольк','разниц','сумм','час','балл'), 'Сопоставь единицы, периоды и исключения до вычисления. Покажи короткий расчёт.',
  'В условном наборе 8 жетонов, из них 3 пробных. Для зачёта остаётся 8 − 3 = 5 жетонов.'),
 (('сда','защи','план','лаб','закры','долг'), 'Проверь приём, дедлайн, пересечения и лимит за визит. Не обещай согласие преподавателя.',
  'В учебной задаче два полностью совпадающих окна в разных местах. Выбирается одно, вторая цель остаётся невыполненной.'),
 (('нуж','мож','справ','услов','заяв'), 'Сверь действие и исключения. Отделяй подачу от получения.',
  'В вымышленном архиве приём и выдача выполняются в разных местах. Из адреса приёма место выдачи вывести нельзя.')]
def hints(text,opt):
    words=norm(text).split()
    ranked=sorted([(sum(any(w.startswith(t) for w in words) for t in tags),i)
                   for i,(tags,_,_) in enumerate(BANK)],key=lambda p:(-p[0],p[1]))
    selected=[i for n,i in ranked if n]
    out=[]
    if opt['patterns']: out.extend(BANK[i][1] for i in selected[:2])
    if opt['examples'] and selected:
        out.append('Примеры приёмов решения. Не переноси факты, числа и ссылки из примеров в ответ.')
        out.extend(BANK[i][2] for i in selected[:opt['examples']])
    return ''.join('\n'+t for t in out)
