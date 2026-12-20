"""Размер задания судье. Контроллер видит длительность и размер, но не вердикты."""
from statistics import median
from .storage import check

RESERVE_PER_ITEM = 700  # приблизительный запас символов под одну оценку при планировании
MIN_OBSERVATIONS = 3
WINDOW = 9
MAX_DELAY = 600
LADDER = (4, 2, 6, 8, 10)


def initial(limit):
    return dict(ceiling=min(10, limit), samples={}, accepted={}, ignored_times=0,
                shrinks=0, malformed=0, checked=0, disagreements=0, multi=0, current=None, last_reason='')


def choices(fit):
    if fit == 1:
        return [1]
    return list(dict.fromkeys([n for n in LADDER if n <= fit] + [fit]))


def choose(ctrl, costs):
    """For similar-length inputs, pilot admissible caps then minimize median wall seconds/item."""
    fit = min(len(costs), ctrl['ceiling'])
    check(fit > 0, 'Пустой пакет')
    typical = median(costs[:fit])
    bucket = 'short' if typical <= 2000 else ('medium' if typical <= 5000 else 'long')
    candidates = choices(fit)
    history = ctrl['samples'].get(bucket, {})
    cold = next((k for k in candidates if len(history.get(str(k), [])) < MIN_OBSERVATIONS), None)
    if cold is not None:
        chosen = cold
    else:
        rates = {k: median(history[str(k)]) for k in candidates}
        # If rates are close, prefer the smaller context.
        chosen = min(k for k in candidates if rates[k] <= min(rates.values()) * 1.05)
    ctrl['current'] = dict(n=chosen, fits=fit, bucket=bucket, mode=(
        'single' if fit == 1 else 'pilot' if cold is not None else 'measured'))
    return chosen


def observe(ctrl, n, elapsed):
    current = ctrl['current']
    check(current and current['n'] == n, 'Размер пакета изменился до подтверждения')
    k = str(n)
    ctrl['accepted'][k] = ctrl['accepted'].get(k, 0) + 1
    if isinstance(elapsed, (int, float)) and 0.1 <= elapsed <= MAX_DELAY:
        times = ctrl['samples'].setdefault(current['bucket'], {}).setdefault(k, [])
        times.append(round(elapsed / n, 5))
        del times[:-WINDOW]
    else:
        ctrl['ignored_times'] += 1
    ctrl['current'] = None


def shrink(ctrl, n, reason):
    check(n > 1, 'Осталась одна карточка. Проверьте её целиком или задайте другой бюджет через resize.')
    ctrl['ceiling'] = min(ctrl['ceiling'], max(1, n // 2))
    ctrl['shrinks'] += 1
    ctrl['last_reason'] = reason
    ctrl['current'] = None


def status(ctrl):
    if not ctrl:
        return None
    rates = {bucket: {n: dict(count=len(seq), median_seconds_per_item=round(median(seq), 4))
                      for n, seq in ns.items()} for bucket, ns in ctrl['samples'].items()}
    return {**{k: v for k, v in ctrl.items() if k != 'samples'}, 'measurements': rates,
            'reply_reserve_each': RESERVE_PER_ITEM}
