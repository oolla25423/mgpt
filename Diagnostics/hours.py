"""Narrow deterministic tool for one field of a Russian course syllabus.
Input documents must already be scoped by permissions, institution, programme and version.
Use only when scoped=True and a trusted source -> subject mapping has been supplied.
"""
import re
from collections import defaultdict
from decimal import Decimal
from unicodedata import normalize

def norm(text):
    return ' '.join(re.findall(r'[а-яa-z0-9]+',normalize('NFKC',text).casefold().replace('ё','е')))

FIELD = re.compile(r'(?im)^[ \t]*(?:[–—−•-][ \t]*)?самостоятельная\s+работа\s*[–—−:-]\s*(\d{1,4}(?:[.,]\d{1,3})?)\s*акад\.?\s*час(?:а|ов)?(?=\s|[.;,]|$)')
TITLE = r'«([^«»\n]{2,210})»'
PROBE = [
    re.compile(x, re.I) for x in [
      r'сколько (?:академических )?часов (?:самостоятельной работы|отведено на самостоятельную работу) по (?:дисциплине )?'+TITLE,
      r'(?:сколько часов на самостоятельную работу|какой объем самостоятельной работы) (?:в программе|по курсу|по предмету) '+TITLE,
      TITLE+r'[ ,–—-]+сколько часов (?:на самостоятельную работу|самостоятельной работы)',
      r'на сколько часов отличается самостоятельная работа по (?:курсам )?'+TITLE+' и '+TITLE,
      r'сравни (?:часы|объем) самостоятельной работы по (?:курсам )?'+TITLE+' и '+TITLE
    ]
]

def parse_question(question):
    text=' '.join(question.strip().rstrip('?.!').casefold().replace('ё','е').split())
    for regex in PROBE:
        match=regex.fullmatch(text)
        if match:return list(match.groups())
    return []

def num(d):
    return format(d.normalize(),'f').replace('.',',')

class Workload:
    def __init__(self, documents, titles, *, scoped=False):
        self.by_name=defaultdict(set)
        self.rows=defaultdict(list)
        self.titles=titles
        self.scoped=scoped
        for source,label in titles.items():
            if not isinstance(label,str) or not norm(label):
                raise ValueError("Нужно однозначное название курса для каждого документа.")
            self.by_name[norm(label)].add(source)
        for doc in documents:
            src=doc['source']
            if src not in titles:continue
            body=doc['body']
            if not re.search(r'общая\s+трудо[её]мкость',body,re.I):continue
            for match in FIELD.finditer(body):
                value=Decimal(match[1].replace(',','.'))
                self.rows[src].append((value,dict(id=doc['id'],source=src,location=doc['place'],quote=match[0].strip())))

    def try_question(self,question,*,given='',as_of=''):
        # Additional conditions or a reference date require a separate applicability check.
        if not self.scoped or given.strip() or as_of.strip():return None
        subjects=parse_question(question)
        return self.lookup(subjects) if subjects else None

    def lookup(self,subjects):
        if not self.scoped or not 1<=len(subjects)<=2 or len(set(map(norm,subjects)))!=len(subjects):return None
        names=[];values=[];refs=[]
        for title in subjects:
            possible=self.by_name.get(norm(title),set())
            if not possible:return None
            if len(possible)!=1:
                return dict(action='уточнение',answer='Уточните программу, группу или год набора. Нашлось несколько документов по одной дисциплине.',citations=[],evidence=[])
            src=next(iter(possible))
            rows=self.rows[src]
            if not rows:return None
            distinct={n for n,ref in rows}
            if len(distinct)!=1:return None
            value,reference=rows[0]
            names.append(self.titles[src]);values.append(value);refs.append(reference)
        statements=[f'«{label}» – {num(value)} акад. ч.' for label,value in zip(names,values)]
        result='Самостоятельная работа по строке учебной нагрузки. '+' '.join(statements)
        if len(values)==2:
            delta=values[0]-values[1]
            result+=(' Объём одинаковый.' if not delta else f' По дисциплине «{names[0 if delta>0 else 1]}» на {num(abs(delta))} акад. ч. больше.')
        return dict(action='ответ',answer=result,citations=[ref['id'] for ref in refs],evidence=refs)


def split_search(question, rank, k=5):
    """Probe one retrieval per comparison operand. No references or labels passed here.
    rank(text) returns an ordered list of fragment IDs. Reserve alternating places.
    Returns None if this format is unsupported.
    """
    subjects=parse_question(question)
    if len(subjects)!=2 or norm(subjects[0])==norm(subjects[1]):return None
    lists=[rank(f'Сколько часов самостоятельной работы по дисциплине «{subject}»?') for subject in subjects]
    chosen=[]
    for i in range(max(map(len,lists))):
        for hits in lists:
            if len(hits)>i and hits[i] not in chosen:chosen.append(hits[i])
            if len(chosen)>=k:return chosen
    return chosen
