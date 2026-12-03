"""Метрики доходности и риска.

Соглашения:
* TWR считается по дневным доходностям с денежными потоками «в начале дня»:
  r_t = V_t / (V_{t-1} + F_t) − 1. Это единственный корректный вариант, когда
  первый день начинается с нулевого портфеля и пополнения.
* XIRR — денежно-взвешенная доходность с точки зрения инвестора: пополнение
  портфеля отрицательный поток, вывод и итоговая стоимость — положительные.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date

from app.services.portfolio import ValuationPoint

EPS = 1e-12
TRADING_DAYS = 252

#: меньше 30 наблюдений — бутстрэп даёт слишком грубую картину
MIN_MONTE_CARLO_OBSERVATIONS = 30
#: фиксированное зерно: при одном и том же наборе данных график не «прыгает»
MONTE_CARLO_SEED = 20240517
MONTE_CARLO_MAX_SIMULATIONS = 5000
#: горизонты симуляции в торговых днях
MC_HORIZONS = {"1M": 21, "3M": 63, "6M": 126, "1Y": 252, "3Y": 756}


@dataclass
class ReturnSeries:
    dates: list[date]
    daily: list[float]           # дневные доходности
    index: list[float]           # накопленный индекс, старт = 1.0

    @property
    def total(self) -> float:
        return self.index[-1] - 1.0 if self.index else 0.0


def twr_returns(
    points: list[ValuationPoint], opening_value: float | None = None
) -> ReturnSeries:
    """Дневные доходности портфеля, очищенные от вводов/выводов.

    ``opening_value`` — стоимость портфеля на день перед началом периода.
    Без неё расчёт за короткий период стартовал бы от случайного платежа
    первого дня и давал бы бессмысленные тысячи процентов.
    """
    dates: list[date] = []
    daily: list[float] = []
    index: list[float] = []
    acc = 1.0
    prev_total: float | None = opening_value if (opening_value or 0) > EPS else None

    for point in points:
        if prev_total is None:
            # портфель начинается с нуля: базой служит сам ввод денег
            base = point.external_flow
            r = (point.total / base - 1.0) if base > EPS else 0.0
        else:
            base = prev_total + point.external_flow
            r = (point.total / base - 1.0) if base > EPS else 0.0
        # защита от мусорных выбросов при обнулении портфеля
        if not math.isfinite(r):
            r = 0.0
        acc *= 1.0 + r
        dates.append(point.day)
        daily.append(r)
        index.append(acc)
        prev_total = point.total

    return ReturnSeries(dates=dates, daily=daily, index=index)


MIN_ANNUALIZE_DAYS = 30


def annualize(total_return: float, days: int) -> float | None:
    """Приводит доходность к году. На окне меньше месяца не считаем —
    возведение в степень 1/years превращает шум в тысячи процентов."""
    if days < MIN_ANNUALIZE_DAYS:
        return None
    base = 1.0 + total_return
    if base <= 0:
        return -1.0
    years = days / 365.25
    return base ** (1.0 / years) - 1.0


def stdev(values: list[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    return math.sqrt(var)


def volatility(daily: list[float], trading_days: int = TRADING_DAYS) -> float:
    """Годовая волатильность из дневных доходностей."""
    return stdev(daily) * math.sqrt(trading_days)


def downside_deviation(
    daily: list[float], mar_daily: float, trading_days: int = TRADING_DAYS
) -> float:
    below = [min(r - mar_daily, 0.0) for r in daily]
    if len(below) < 2:
        return 0.0
    var = sum(v**2 for v in below) / (len(below) - 1)
    return math.sqrt(var) * math.sqrt(trading_days)


def percentile(values: list[float], q: float) -> float:
    """Квантиль с линейной интерполяцией между соседними точками."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * min(max(q, 0.0), 1.0)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def historical_var(daily: list[float], level: float = 0.95) -> float | None:
    """Исторический VaR: граница худших (1−level) дневных доходностей.

    Возвращается доходность со знаком: −0,02 значит «потеря до 2 %».
    Уровень 0.95 — 5 % худших дней.
    """
    if len(daily) < 2:
        return None
    return percentile(daily, 1.0 - level)


def expected_shortfall(daily: list[float], level: float = 0.95) -> float | None:
    """Expected Shortfall (CVaR): средний убыток за границей VaR."""
    if len(daily) < 2:
        return None
    var = historical_var(daily, level)
    if var is None:
        return None
    tail = [r for r in daily if r <= var]
    if not tail:
        return var
    return sum(tail) / len(tail)


def annualize_risk(value: float | None, trading_days: int = TRADING_DAYS) -> float | None:
    """Оценка дневного риска в годовом выражении (масштаб √252)."""
    if value is None:
        return None
    return value * math.sqrt(trading_days)


def covariance(a: list[float], b: list[float]) -> float | None:
    """Выборочная ковариация дневных доходностей (несмещённая)."""
    n = min(len(a), len(b))
    if n < 3:
        return None
    x, y = a[:n], b[:n]
    mx = sum(x) / n
    my = sum(y) / n
    return sum((x[i] - mx) * (y[i] - my) for i in range(n)) / (n - 1)


def correlation(a: list[float], b: list[float]) -> float | None:
    """Корреляция Пирсона; None, если ряд вырожденный (нет движения)."""
    n = min(len(a), len(b))
    if n < 3:
        return None
    cov = covariance(a, b)
    if cov is None:
        return None
    sx = stdev(a[:n])
    sy = stdev(b[:n])
    if sx < EPS or sy < EPS:
        return None
    return max(-1.0, min(1.0, cov / (sx * sy)))


# --------------------------------------------------------------- коинтеграция

#: меньше наблюдений — тест слишком нестабилен, чтобы что-то утверждать
MIN_COINTEGRATION_OBSERVATIONS = 60
#: максимальное число лагов в ADF-регрессии
MAX_COINTEGRATION_LAGS = 2

#: асимптотические критические значения Engle–Granger (константа, без тренда,
#: две переменные) для 1 %, 5 % и 10 %.
_EG_ASYMPTOTIC = (-3.90, -3.34, -3.04)
#: те же значения для конечных выборок; между узлами интерполируем по 1/T
_EG_TABLE = (
    (50, (-4.12, -3.29, -2.90)),
    (100, (-3.98, -3.34, -3.01)),
    (250, (-3.92, -3.35, -3.04)),
)


def _eg_critical(n: int) -> tuple[float, float, float]:
    """Приближённые критические значения Engle–Granger для выборки длины n."""
    if n <= _EG_TABLE[0][0]:
        return _EG_TABLE[0][1]
    if n >= _EG_TABLE[-1][0]:
        # плавно уходим от последнего узла к асимптотике
        x_lo, v_lo = 1.0 / _EG_TABLE[-1][0], _EG_TABLE[-1][1]
        x = 1.0 / n
        ratio = (x_lo - x) / x_lo if x_lo > 0 else 0.0
        return tuple(v_lo[i] + (_EG_ASYMPTOTIC[i] - v_lo[i]) * ratio for i in range(3))  # type: ignore[return-value]
    for (n_hi, v_hi), (n_lo, v_lo) in zip(_EG_TABLE, _EG_TABLE[1:]):
        if n_hi <= n <= n_lo:
            x = 1.0 / n
            x_hi, x_lo = 1.0 / n_hi, 1.0 / n_lo
            weight = (x - x_hi) / (x_lo - x_hi)
            return tuple(v_hi[i] + (v_lo[i] - v_hi[i]) * weight for i in range(3))  # type: ignore[return-value]
    return _EG_ASYMPTOTIC


def _invert(matrix: list[list[float]]) -> list[list[float]] | None:
    """Обратная матрица методом Гаусса–Жордана; None для вырожденной."""
    n = len(matrix)
    work = [
        [float(value) for value in row] + [1.0 if i == j else 0.0 for j in range(n)]
        for i, row in enumerate(matrix)
    ]
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(work[row][col]))
        if abs(work[pivot][col]) < EPS:
            return None
        work[col], work[pivot] = work[pivot], work[col]
        divisor = work[col][col]
        for j in range(col, 2 * n):
            work[col][j] /= divisor
        for row in range(n):
            if row == col:
                continue
            factor = work[row][col]
            if abs(factor) < EPS:
                continue
            for j in range(col, 2 * n):
                work[row][j] -= factor * work[col][j]
    return [row[n:] for row in work]


def _ols(
    rows: list[list[float]], target: list[float]
) -> tuple[list[float], list[list[float]], float] | None:
    """МНК: коэффициенты, (X'X)⁻¹ и сумма квадратов остатков."""
    k = len(rows[0])
    xtx = [[0.0] * k for _ in range(k)]
    xty = [0.0] * k
    for row, value in zip(rows, target):
        for i in range(k):
            xty[i] += row[i] * value
            for j in range(i, k):
                xtx[i][j] += row[i] * row[j]
    for i in range(k):
        for j in range(i):
            xtx[i][j] = xtx[j][i]
    inv = _invert(xtx)
    if inv is None:
        return None
    coef = [sum(inv[i][j] * xty[j] for j in range(k)) for i in range(k)]
    ssr = 0.0
    for row, value in zip(rows, target):
        resid = value - sum(row[i] * coef[i] for i in range(k))
        ssr += resid * resid
    return coef, inv, ssr


def _adf(series: list[float], max_lag: int | None = None) -> dict | None:
    """ADF-тест: t-статистика коэффициента при уровне ряда.

    Лаг выбирается по AIC в пределах Schwert-правила (не больше двух),
    регрессия включает константу. Возвращает также число наблюдений и лаг.
    """
    n = len(series)
    if n < 20:
        return None
    diffs = [series[i] - series[i - 1] for i in range(1, n)]
    schwert = int(12.0 * (n / 100.0) ** 0.25)
    limit = MAX_COINTEGRATION_LAGS if max_lag is None else max_lag
    max_lag = max(0, min(limit, schwert, (n - 8) // 4))

    best: dict | None = None
    for lag in range(max_lag + 1):
        start = lag + 1
        nobs = n - start
        k = lag + 2
        if nobs <= k + 2:
            continue
        rows: list[list[float]] = []
        target: list[float] = []
        for t in range(start, n):
            row = [series[t - 1]]
            for i in range(1, lag + 1):
                row.append(diffs[t - 1 - i])
            row.append(1.0)
            rows.append(row)
            target.append(diffs[t - 1])
        fit = _ols(rows, target)
        if fit is None:
            continue
        coef, inv, ssr = fit
        if ssr < EPS:
            return {
                "statistic": -50.0,
                "lag": lag,
                "observations": nobs,
                "ssr": ssr,
            }
        sigma2 = ssr / (nobs - k)
        se = math.sqrt(max(sigma2 * inv[0][0], EPS))
        statistic = coef[0] / se
        aic = nobs * math.log(ssr / nobs) + 2.0 * k
        if best is None or aic < best["aic"]:
            best = {
                "statistic": statistic,
                "lag": lag,
                "observations": nobs,
                "ssr": ssr,
                "aic": aic,
            }
    return best


def cointegration(
    left_prices: list[float],
    right_prices: list[float],
    max_lag: int = MAX_COINTEGRATION_LAGS,
) -> dict | None:
    """Тест коинтеграции Энгла–Грейнджера по логарифмам цен.

    Шаг 1 — МНК-регрессия log(left) на log(right), шаг 2 — ADF по остаткам.
    Нулевая гипотеза — остатки нестационарны, то есть коинтеграции нет.
    Критические значения приближённые (Engle–Granger, константа, без тренда).
    """
    n = min(len(left_prices), len(right_prices))
    if n < MIN_COINTEGRATION_OBSERVATIONS:
        return None
    left = left_prices[:n]
    right = right_prices[:n]
    if any(value <= EPS for value in left) or any(value <= EPS for value in right):
        return None

    y = [math.log(value) for value in left]
    x = [math.log(value) for value in right]
    mx = sum(x) / n
    my = sum(y) / n
    sxx = sum((value - mx) ** 2 for value in x)
    if sxx < EPS:
        return None
    sxy = sum((x[i] - mx) * (y[i] - my) for i in range(n))
    beta = sxy / sxx
    alpha = my - beta * mx
    spread = [y[i] - alpha - beta * x[i] for i in range(n)]

    adf = _adf(spread, max_lag)
    if adf is None:
        return None

    statistic = adf["statistic"]
    critical_1, critical_5, critical_10 = _eg_critical(n)
    if statistic <= critical_1:
        confidence = 99
    elif statistic <= critical_5:
        confidence = 95
    elif statistic <= critical_10:
        confidence = 90
    else:
        confidence = None

    # скорость возврата спреда к среднему: AR(1) без константы.
    # Для нестационарного спреда «полураспад» смысла не имеет.
    phi_num = sum(spread[i] * spread[i - 1] for i in range(1, n))
    phi_den = sum(spread[i - 1] ** 2 for i in range(1, n))
    phi = phi_num / phi_den if phi_den > EPS else None
    half_life = (
        -math.log(2.0) / math.log(phi)
        if phi and 0.0 < phi < 1.0 and statistic <= critical_10
        else None
    )

    return {
        "method": "Engle–Granger: МНК по лог-ценам, ADF по остаткам",
        "observations": n,
        "lag": adf["lag"],
        "alpha": alpha,
        "beta": beta,
        "statistic": statistic,
        "critical_1": critical_1,
        "critical_5": critical_5,
        "critical_10": critical_10,
        "is_cointegrated": statistic <= critical_5,
        "confidence": confidence,
        "half_life": half_life,
    }


def pair_statistics(
    a: list[float],
    b: list[float],
    left_prices: list[float] | None = None,
    right_prices: list[float] | None = None,
) -> dict | None:
    """Корреляция, ковариация и коинтеграция для пары активов."""
    n = min(len(a), len(b))
    if n < 3:
        return None
    cov = covariance(a, b)
    corr = correlation(a, b)
    if cov is None or corr is None:
        return None
    result = {
        "observations": n,
        "correlation": corr,
        "covariance": cov,
        "covariance_annual": cov * TRADING_DAYS,
    }
    if left_prices is not None and right_prices is not None:
        result["cointegration"] = cointegration(left_prices, right_prices)
    return result


def monte_carlo_forecast(
    daily: list[float],
    initial_value: float,
    horizon_days: int,
    simulations: int = 1000,
    seed: int = MONTE_CARLO_SEED,
) -> dict | None:
    """Бутстрэп-симуляция стоимости портфеля на горизонте вперёд.

    Дневные доходности выбираются из исторического ряда случайно и с
    возвращением. В отличие от нормального распределения бутстрэп сохраняет
    реальные «толстые хвосты» и асимметрию: редкие обвалы выпадают с той же
    частотой, с какой случались в истории портфеля. Начальная стоимость —
    текущая оценка портфеля, поэтому результат читается в рублях.

    Возвращает None, если истории недостаточно для осмысленной оценки.
    """
    observations = len(daily)
    if observations < MIN_MONTE_CARLO_OBSERVATIONS or initial_value <= EPS or horizon_days < 1:
        return None

    simulations = max(1, min(int(simulations), MONTE_CARLO_MAX_SIMULATIONS))
    rng = random.Random(seed)

    paths: list[list[float]] = []
    finals: list[float] = []
    for _ in range(simulations):
        value = initial_value
        path: list[float] = []
        for _ in range(horizon_days):
            value *= 1.0 + daily[rng.randrange(observations)]
            if value < 0.0:
                value = 0.0
            path.append(value)
        paths.append(path)
        finals.append(value)

    # проценты считаем по каждому дню поперёк всех сценариев
    columns = zip(*paths)
    points: list[dict] = [
        {
            "day": 0,
            "p5": round(initial_value, 2),
            "p25": round(initial_value, 2),
            "p50": round(initial_value, 2),
            "p75": round(initial_value, 2),
            "p95": round(initial_value, 2),
            "mean": round(initial_value, 2),
        }
    ]
    for day, column in enumerate(columns, start=1):
        values = list(column)
        points.append(
            {
                "day": day,
                "p5": round(percentile(values, 0.05), 2),
                "p25": round(percentile(values, 0.25), 2),
                "p50": round(percentile(values, 0.50), 2),
                "p75": round(percentile(values, 0.75), 2),
                "p95": round(percentile(values, 0.95), 2),
                "mean": round(sum(values) / simulations, 2),
            }
        )

    final = {
        "p5": percentile(finals, 0.05),
        "p25": percentile(finals, 0.25),
        "p50": percentile(finals, 0.50),
        "p75": percentile(finals, 0.75),
        "p95": percentile(finals, 0.95),
        "mean": sum(finals) / simulations,
        "min": min(finals),
        "max": max(finals),
    }
    returns = {
        key: (value / initial_value - 1.0) if initial_value > EPS else None
        for key, value in final.items()
    }

    losses = sum(1 for value in finals if value < initial_value - EPS)
    deep_losses = sum(1 for value in finals if value < initial_value * 0.9 - EPS)

    # VaR/ES на горизонте — в рублях и как доля начальной стоимости.
    # Если даже 5%-й квантиль выше старта, риск убытка считаем нулевым.
    var_value = max(initial_value - final["p5"], 0.0)
    tail = [value for value in finals if value <= final["p5"]]
    es_value = max(initial_value - (sum(tail) / len(tail)), 0.0) if tail else var_value

    return {
        "simulations": simulations,
        "observations": observations,
        "horizon_days": horizon_days,
        "initial_value": round(initial_value, 2),
        "annual_volatility": volatility(daily),
        "probability_of_loss": losses / simulations,
        "probability_of_loss_10": deep_losses / simulations,
        "var_95": var_value,
        "var_95_pct": var_value / initial_value if initial_value > EPS else None,
        "es_95": es_value,
        "es_95_pct": es_value / initial_value if initial_value > EPS else None,
        "expected_return": returns["mean"],
        "median_return": returns["p50"],
        "final": {key: round(value, 2) for key, value in final.items()},
        "returns": {
            key: round(value, 6) if value is not None else None
            for key, value in returns.items()
        },
        "points": points,
    }


def calmar(annual_return: float | None, max_dd: float) -> float | None:
    """Calmar: годовая доходность на единицу максимальной просадки."""
    if annual_return is None or max_dd >= -EPS:
        return None
    return annual_return / abs(max_dd)


def sharpe(annual_return: float, annual_vol: float, risk_free: float) -> float | None:
    if annual_vol < EPS:
        return None
    return (annual_return - risk_free) / annual_vol


def sortino(
    annual_return: float, daily: list[float], risk_free: float, trading_days: int = TRADING_DAYS
) -> float | None:
    mar_daily = (1.0 + risk_free) ** (1.0 / trading_days) - 1.0
    dd = downside_deviation(daily, mar_daily, trading_days)
    if dd < EPS:
        return None
    return (annual_return - risk_free) / dd


def beta_alpha(
    portfolio: list[float], benchmark: list[float], risk_free: float = 0.0
) -> tuple[float | None, float | None, float | None]:
    """Бета, альфа (годовая) и корреляция против бенчмарка."""
    n = min(len(portfolio), len(benchmark))
    if n < 3:
        return None, None, None
    p = portfolio[-n:]
    b = benchmark[-n:]
    mp = sum(p) / n
    mb = sum(b) / n
    cov = sum((p[i] - mp) * (b[i] - mb) for i in range(n)) / (n - 1)
    var_b = sum((b[i] - mb) ** 2 for i in range(n)) / (n - 1)
    if var_b < EPS:
        return None, None, None
    beta = cov / var_b

    sp = stdev(p)
    sb = stdev(b)
    corr = cov / (sp * sb) if sp > EPS and sb > EPS else None

    rf_daily = (1.0 + risk_free) ** (1.0 / TRADING_DAYS) - 1.0
    alpha_daily = (mp - rf_daily) - beta * (mb - rf_daily)
    alpha_annual = (1.0 + alpha_daily) ** TRADING_DAYS - 1.0
    return beta, alpha_annual, corr


def max_drawdown(index: list[float]) -> tuple[float, date | None, date | None]:
    """Максимальная просадка накопленного индекса."""
    if not index:
        return 0.0, None, None
    peak = index[0]
    worst = 0.0
    peak_i = 0
    worst_peak_i = 0
    worst_i = 0
    for i, value in enumerate(index):
        if value > peak:
            peak = value
            peak_i = i
        if peak > EPS:
            dd = value / peak - 1.0
            if dd < worst:
                worst = dd
                worst_peak_i = peak_i
                worst_i = i
    return worst, worst_peak_i, worst_i


def xirr(flows: list[tuple[date, float]], guess: float = 0.1) -> float | None:
    """Внутренняя норма доходности с учётом дат (аналог XIRR в Excel)."""
    flows = [(d, a) for d, a in flows if abs(a) > EPS]
    if len(flows) < 2:
        return None
    if not (any(a > 0 for _, a in flows) and any(a < 0 for _, a in flows)):
        return None

    flows.sort(key=lambda x: x[0])
    t0 = flows[0][0]
    times = [(d - t0).days / 365.0 for d, _ in flows]
    amounts = [a for _, a in flows]

    def npv(rate: float) -> float:
        total = 0.0
        for amount, t in zip(amounts, times):
            total += amount / (1.0 + rate) ** t
        return total

    # Ньютон
    rate = guess
    for _ in range(60):
        if rate <= -0.999999:
            break
        value = npv(rate)
        derivative = 0.0
        for amount, t in zip(amounts, times):
            derivative -= t * amount / (1.0 + rate) ** (t + 1.0)
        if abs(derivative) < EPS:
            break
        step = value / derivative
        new_rate = rate - step
        if not math.isfinite(new_rate):
            break
        if abs(new_rate - rate) < 1e-9:
            return new_rate
        rate = max(new_rate, -0.9999)

    # запасная бисекция
    lo, hi = -0.9999, 100.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-9:
            return mid
        if f_lo * f_mid < 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def money_weighted_return(
    external_flows: list[tuple[date, float]],
    final_value: float,
    as_of: date,
    opening_value: float | None = None,
    opening_date: date | None = None,
) -> float | None:
    """XIRR портфеля: пополнения — минус, вывод и остаток — плюс.

    Если период начинается не с нуля, стоимость портфеля на его начало
    входит в поток как первоначальное вложение.
    """
    flows = [(d, -amount) for d, amount in external_flows]
    if opening_value and opening_value > EPS and opening_date is not None:
        flows.append((opening_date, -opening_value))
    if final_value > EPS:
        flows.append((as_of, final_value))
    return xirr(flows)


@dataclass
class MetricsBundle:
    start: date | None
    end: date | None
    days: int
    observations: int
    twr: float
    twr_annual: float | None
    xirr: float | None
    volatility: float
    max_drawdown: float
    max_drawdown_start: date | None
    max_drawdown_end: date | None
    max_drawdown_days: int | None
    var_95_daily: float | None
    es_95_daily: float | None
    var_99_daily: float | None
    es_99_daily: float | None
    var_95_annual: float | None
    es_95_annual: float | None
    var_99_annual: float | None
    es_99_annual: float | None
    worst_day: float | None
    worst_day_date: date | None
    best_day: float | None
    best_day_date: date | None
    sharpe: float | None
    sortino: float | None
    calmar: float | None
    beta: float | None
    alpha: float | None
    correlation: float | None
    benchmark_code: str | None
    benchmark_return: float | None
    risk_free_rate: float


def compute_metrics(
    points: list[ValuationPoint],
    external_flows: list[tuple[date, float]],
    final_value: float,
    risk_free: float,
    benchmark_daily: list[float] | None = None,
    benchmark_code: str | None = None,
    benchmark_total: float | None = None,
    opening_value: float | None = None,
) -> MetricsBundle:
    if not points:
        return MetricsBundle(
            start=None, end=None, days=0, observations=0, twr=0.0,
            twr_annual=None, xirr=None, volatility=0.0, max_drawdown=0.0,
            max_drawdown_start=None, max_drawdown_end=None,
            max_drawdown_days=None, var_95_daily=None, es_95_daily=None,
            var_99_daily=None, es_99_daily=None, var_95_annual=None,
            es_95_annual=None, var_99_annual=None, es_99_annual=None,
            worst_day=None, worst_day_date=None, best_day=None,
            best_day_date=None, sharpe=None, sortino=None, calmar=None,
            beta=None, alpha=None, correlation=None,
            benchmark_code=benchmark_code, benchmark_return=benchmark_total,
            risk_free_rate=risk_free,
        )

    series = twr_returns(points, opening_value=opening_value)
    start, end = points[0].day, points[-1].day
    days = (end - start).days or 1
    total = series.total
    annual = annualize(total, days)
    vol = volatility(series.daily)
    dd, dd_from, dd_to = max_drawdown(series.index)
    observations = len(series.daily)

    # На коротком окне крайние квантили — это просто минимум ряда,
    # поэтому 99 % показываем только при достаточной истории.
    var_95 = historical_var(series.daily, 0.95) if observations >= 20 else None
    es_95 = expected_shortfall(series.daily, 0.95) if observations >= 20 else None
    var_99 = historical_var(series.daily, 0.99) if observations >= 60 else None
    es_99 = expected_shortfall(series.daily, 0.99) if observations >= 60 else None

    worst_day = worst_day_date = best_day = best_day_date = None
    if series.daily:
        worst_i = min(range(observations), key=series.daily.__getitem__)
        best_i = max(range(observations), key=series.daily.__getitem__)
        worst_day, worst_day_date = series.daily[worst_i], series.dates[worst_i]
        best_day, best_day_date = series.daily[best_i], series.dates[best_i]

    dd_days = None
    if isinstance(dd_from, int) and isinstance(dd_to, int) and series.dates:
        dd_days = (series.dates[dd_to] - series.dates[dd_from]).days

    beta = alpha = corr = None
    if benchmark_daily:
        beta, alpha, corr = beta_alpha(series.daily, benchmark_daily, risk_free)

    return MetricsBundle(
        start=start,
        end=end,
        days=days,
        observations=observations,
        twr=total,
        twr_annual=annual,
        xirr=money_weighted_return(
            external_flows, final_value, end, opening_value=opening_value, opening_date=start
        ),
        volatility=vol,
        max_drawdown=dd,
        max_drawdown_start=series.dates[dd_from] if isinstance(dd_from, int) and series.dates else None,
        max_drawdown_end=series.dates[dd_to] if isinstance(dd_to, int) and series.dates else None,
        max_drawdown_days=dd_days,
        var_95_daily=var_95,
        es_95_daily=es_95,
        var_99_daily=var_99,
        es_99_daily=es_99,
        var_95_annual=annualize_risk(var_95),
        es_95_annual=annualize_risk(es_95),
        var_99_annual=annualize_risk(var_99),
        es_99_annual=annualize_risk(es_99),
        worst_day=worst_day,
        worst_day_date=worst_day_date,
        best_day=best_day,
        best_day_date=best_day_date,
        sharpe=sharpe(annual, vol, risk_free) if annual is not None else None,
        sortino=sortino(annual, series.daily, risk_free) if annual is not None else None,
        calmar=calmar(annual, dd),
        beta=beta,
        alpha=alpha,
        correlation=corr,
        benchmark_code=benchmark_code,
        benchmark_return=benchmark_total,
        risk_free_rate=risk_free,
    )
