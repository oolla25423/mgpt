"""Запускается локально на Practice. Профили, база Семёна и сеть не нужны."""
from pathlib import Path
from benchmark import run

def main():
    report=run(Path(__file__).resolve().parents[1],True)
    p=report['all_pairs']
    print('Проверка поиска без Qwen и Dot. Запросы о часах самостоятельной работы для двух дисциплин.')
    print('Контрольный снимок',report['snapshot'],'· фрагментов',report['fragments'],'· сравнений',p['n'])
    print()
    for label,key in [
        ('Один запрос. Хотя бы один фрагмент в первой пятёрке', 'bm25_any5'),
        ('Один запрос. Оба среди кандидатов BM25', 'bm25_all_candidates'),
        ('Один запрос. Оба в первой пятёрке', 'bm25_all5'),
        ('Один запрос. Оба в итоговом контексте', 'bm25_all_packed'),
        ('Два запроса. Оба в первой пятёрке', 'two_queries_all5'),
        ('Два запроса. Оба в итоговом контексте', 'two_queries_all_packed')]:
        print(f"{label}  ·  {p[key]} / {p['n']}  ({100*p[key]/p['n']:.1f}%)")
    print()
    print('Проверен рабочий режим compare_mode=split. Он применим только к поддержанным сравнениям дисциплин.')
    from core import routing4
    q='Как сдать лабораторные до ППА, если консультации совпадают?'
    routes,hint=routing4.select(q,'tags')
    print('\nВыбор подсказок в режиме tags. Без обращения к модели.')
    print(q)
    print('Выбраны',', '.join(k['id'] for k in routes))
    print(hint)
    print('\nЭто инструкции для одного запроса. Время приёма и условия сдачи нужно найти в документах.')

if __name__=='__main__':main()
