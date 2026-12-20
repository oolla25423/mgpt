"""Сверка четырёх контрольных запросов без внешних сервисов и записи в рабочую БД."""
from contextlib import closing
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from core.engine import Index, query_text
from core.packets import groups, payloads
from core.storage import check, connect, get, import_cases, ingest, init, one


def main():
    source = Path(__file__).resolve().parents[1] / 'Practice'
    audit = json.loads((source / 'audit.json').read_text(encoding='utf-8'))
    text = (source / 'examples_4.jsonl').read_text(encoding='utf-8')
    questions = [json.loads(line) for line in text.splitlines() if line.strip()]
    check(len(questions) == len(audit['examples']) == 4, 'Ожидалось четыре примера')
    print('Проверяем только выдачу BM25 по готовой нарезке. Векторы и Qwen не используются.')
    with TemporaryDirectory() as tmp:
        home, docs = Path(tmp) / 'project', Path(tmp) / 'docs'
        docs.mkdir()
        copyfile(source / 'fragments_78.jsonl', docs / 'fragments.jsonl')
        init(home)
        with closing(connect(home)) as db:
            ingest(db, docs)
            check(get(db, 'snapshot') == audit['snapshot'], 'Изменился контрольный снимок')
            print('Снимок', get(db, 'snapshot'), '· фрагментов', get(db, 'corpus')['fragments'])
            check(get(db, 'corpus') == audit['corpus'], 'Не совпадает объём базы')
            print(import_cases(db, text, '', 'ai'))
            check(one(db, 'SELECT count(*) FROM questions') == 4, 'Проверьте контрольные вопросы')
            idx = Index(db, {'embedding': '', 'aliases': []})
            hits = 0
            for i, (q, expected) in enumerate(zip(questions, audit['examples']), 1):
                # Из записи для поиска берём только формулировку и открытые вводные.
                top = idx.rank(query_text({'question': q['question'], 'given': q.get('given', '')}))
                refs = [x['id'] for x in q['evidence']]
                positions = [top.index(k)+1 if k in top else None for k in refs]
                print(f"\n{i}. {q['question']}")
                for k, pos in zip(refs, positions):
                    print(' ', k, '· позиция', pos if pos else 'вне первой пятёрки')
                print('  Выдача', ' '.join(top))
                hits += int({'question': q['question'], 'evidence': refs, 'top5': top,
                             'positions': positions} == expected)
            pn = cross = 0
            for batch in groups(payloads(db, 'generate', ''), 4, 14000):
                pn += 1
                cross += int(len({x['source'] for x in batch}) > 1)
            print('\nПакетов с разными источниками', cross, 'из', pn)
            check((pn, cross) == (audit['packages'], audit['cross']), 'Изменилась упаковка')
            print('Совпадений с контрольной выдачей', hits, 'из', len(questions))
            check(hits == len(questions), 'Сверьте версии SQLite и состав снимка с Practice/audit.json')
    print('Проверка закончена. Временная база удалена.')


if __name__ == '__main__':
    main()
