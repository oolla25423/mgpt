"""Короткие инструкции для операций. Здесь нет условий вуза и разметки вопросов."""
from .storage import norm

# id, explicit trigger stems, description used for vector similarity, instruction.
RULES = (
    ('retake', ('ппа','пересда','задолжен','долг'),
     'Повторная промежуточная аттестация, ППА, пересдача задолженности, повторная попытка.',
     'Сверь этап пересдачи и условия допуска. Различай дату попытки и срок ликвидации долга.'),
    ('lab', ('лаборатор','лаб','защит'),
     'Защита лабораторных работ. Сдать лабы, получить допуск, срок выполнения работ.',
     'Отдельно проверь возможность защиты, готовность и допустимое число работ за визит.'),
    ('schedule', ('расписан','консультац','перенос','перенес','совпада','пересеч','когда','план'),
     'Расписание, консультации, даты, переносы, совпадение занятий и свободные окна в плане.',
     'Сверь группу, актуальные даты и пересечения. Оставь в плане только подтверждённые окна.'),
    ('benefit', ('стипенд','пгас','выплат'),
     'Стипендии, выплаты, условия назначения и сохранения стипендии.',
     'Различай право подать заявление и назначение выплаты. Сверь период и вид выплаты.'),
    ('compare', ('сравн','разниц','отличает','больше','меньше'),
     'Сравнить две дисциплины, найти разницу численных показателей или сроков.',
     'Найди значения для обеих сторон. Сравни один показатель в одинаковых единицах и периодах.'),
    ('documents', ('справк','заявлен','бланк','заказат'),
     'Заказ справки, оформление заявления, выдача готового документа.',
     'Проверь, о каком этапе спрашивают. Адрес подачи может отличаться от места выдачи.'),
)
MAX_RULES = 3


def select(text, mode='off', similarities=None, threshold=0.65, disabled=''):
    """Exact triggers first. Optional dense matches never filter the document index."""
    if mode == 'off':
        return [], ''
    words = norm(text).split()
    ranked = []
    for pos, (key, stems, _, rule) in enumerate(RULES):
        hits = sum(any(w.startswith(s) for s in stems) for w in words)
        sim = similarities[pos] if similarities is not None and mode == 'semantic' else None
        if hits or (sim is not None and sim >= threshold):
            ranked.append((-int(hits > 0), -hits, -(sim or 0), pos,
                         dict(id=key, matches=hits, cosine=round(sim, 5) if sim is not None else None), rule))
    # Ablation must not promote a fourth instruction into the vacated slot.
    chosen = [r for r in sorted(ranked)[:MAX_RULES] if r[-2]['id'] != disabled]
    return [r[-2] for r in chosen], ''.join('\n' + r[-1] for r in chosen)
