"""Black-Scholes option pricing, intraday payoff modeling, and portfolio Greeks."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .models import OptionLegSpec, PortfolioGreeks, TrackedPosition


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


@dataclass(slots=True)
class BSQuote:
    price: float
    delta: float
    gamma: float
    theta: float  # Per calendar day
    vega: float   # Per 1% IV move


@dataclass(slots=True)
class PayoffPreview:
    prices: list[float]
    expiration_pnl_usd: list[float]
    intraday_t2h_pnl_usd: list[float]
    breakevens: list[float]
    prob_of_profit_pct: float
    expected_move_1sigma: float
    net_theta_per_hour_usd: float
    net_delta: float
    net_gamma: float
    net_vega_usd: float


def bs_price_and_greeks(
    spot: float,
    strike: float,
    t_years: float,
    iv: float,
    right: str,
    r: float = 0.042,
) -> BSQuote:
    """Black-Scholes European option price and Greeks using stdlib math."""
    s = max(spot, 1e-4)
    k = max(strike, 1e-4)
    sigma = max(iv, 0.02)
    t = max(t_years, 1e-5)

    sqrt_t = math.sqrt(t)
    d1 = (math.log(s / k) + (r + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    disc = math.exp(-r * t)
    pdf_d1 = _norm_pdf(d1)

    is_call = right.upper() == "C"
    if is_call:
        price = s * _norm_cdf(d1) - k * disc * _norm_cdf(d2)
        delta = _norm_cdf(d1)
        theta_annual = -(s * pdf_d1 * sigma) / (2.0 * sqrt_t) - r * k * disc * _norm_cdf(d2)
    else:
        price = k * disc * _norm_cdf(-d2) - s * _norm_cdf(-d1)
        delta = _norm_cdf(d1) - 1.0
        theta_annual = -(s * pdf_d1 * sigma) / (2.0 * sqrt_t) + r * k * disc * _norm_cdf(-d2)

    gamma = pdf_d1 / (s * sigma * sqrt_t)
    vega = (s * pdf_d1 * sqrt_t) / 100.0
    theta_daily = theta_annual / 365.0

    return BSQuote(
        price=max(0.0001, round(price, 4)),
        delta=round(delta, 4),
        gamma=round(gamma, 5),
        theta=round(theta_daily, 4),
        vega=round(vega, 4),
    )


def _intrinsic_leg_value(spot: float, leg: OptionLegSpec) -> float:
    if leg.right.upper() == "C":
        return max(0.0, spot - leg.strike)
    return max(0.0, leg.strike - spot)


def compute_payoff_curve(
    legs: list[OptionLegSpec],
    entry_price: float,
    is_credit: bool,
    spot: float,
    iv: float,
    dte_days: int,
    quantity: int = 1,
    eval_horizon_hours: float = 2.0,
) -> PayoffPreview:
    """Compute Expiration + Intraday (T+2h) Black-Scholes P&L curves and key stats."""
    if spot <= 0 or not legs:
        return PayoffPreview([], [], [], [], 50.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    eff_iv = max(iv, 0.12)
    # Effective remaining years (floor at 0.25 trading day for 0DTE intraday)
    t_now = max(float(dte_days), 0.35) / 365.0
    t_after = max(1e-4, t_now - (eval_horizon_hours / (24.0 * 365.0)))

    # Signed entry cashflow per share: debit paid is negative initial cash, credit collected is positive
    signed_entry = abs(entry_price) if is_credit else -abs(entry_price)
    grid = np.linspace(spot * 0.94, spot * 1.06, 61)
    prices = [round(float(p), 2) for p in grid]

    exp_pnls: list[float] = []
    t2h_pnls: list[float] = []

    for px in prices:
        exp_val = 0.0
        t2h_val = 0.0
        for leg in legs:
            sign = 1.0 if leg.action.upper() == "BUY" else -1.0
            leg_iv = leg.implied_vol if leg.implied_vol > 0.02 else eff_iv
            exp_val += sign * leg.ratio * _intrinsic_leg_value(px, leg)
            q_after = bs_price_and_greeks(px, leg.strike, t_after, leg_iv, leg.right)
            t2h_val += sign * leg.ratio * q_after.price
        exp_pnls.append(round((exp_val + signed_entry) * 100.0 * quantity, 2))
        t2h_pnls.append(round((t2h_val + signed_entry) * 100.0 * quantity, 2))

    # Find exact zero-crossing breakevens on expiration curve
    breakevens: list[float] = []
    for i in range(len(prices) - 1):
        y1, y2 = exp_pnls[i], exp_pnls[i + 1]
        if y1 == 0.0:
            breakevens.append(prices[i])
        elif (y1 < 0 < y2) or (y1 > 0 > y2):
            frac = abs(y1) / (abs(y1) + abs(y2))
            be = prices[i] + frac * (prices[i + 1] - prices[i])
            breakevens.append(round(be, 2))

    # Aggregate net Greeks at current spot
    net_delta = 0.0
    net_gamma = 0.0
    net_theta_day = 0.0
    net_vega = 0.0
    for leg in legs:
        sign = 1.0 if leg.action.upper() == "BUY" else -1.0
        leg_iv = leg.implied_vol if leg.implied_vol > 0.02 else eff_iv
        g = bs_price_and_greeks(spot, leg.strike, t_now, leg_iv, leg.right)
        net_delta += sign * leg.ratio * g.delta * 100.0 * quantity
        net_gamma += sign * leg.ratio * g.gamma * 100.0 * quantity
        net_theta_day += sign * leg.ratio * g.theta * 100.0 * quantity
        net_vega += sign * leg.ratio * g.vega * 100.0 * quantity

    # Lognormal Probability of Profit across expiration grid (with 1/px Jacobian)
    sigma_t = eff_iv * math.sqrt(t_now)
    weights: list[float] = []
    profitable_w = 0.0
    for px, pnl in zip(prices, exp_pnls):
        z = (math.log(px / spot) - (0.042 - 0.5 * eff_iv * eff_iv) * t_now) / max(sigma_t, 1e-4)
        w = _norm_pdf(z) / max(px, 1e-4)
        weights.append(w)
        if pnl > 0:
            profitable_w += w
    total_w = sum(weights) or 1.0
    pop_pct = round((profitable_w / total_w) * 100.0, 1)

    # Intraday 1-sigma expected move (~6.5 trading hours / 252 days)
    expected_move = round(spot * eff_iv * math.sqrt(max(dte_days, 1) / 252.0), 2)

    return PayoffPreview(
        prices=prices,
        expiration_pnl_usd=exp_pnls,
        intraday_t2h_pnl_usd=t2h_pnls,
        breakevens=breakevens,
        prob_of_profit_pct=pop_pct,
        expected_move_1sigma=expected_move,
        net_theta_per_hour_usd=round(net_theta_day / 6.5, 2),
        net_delta=round(net_delta, 2),
        net_gamma=round(net_gamma, 3),
        net_vega_usd=round(net_vega, 2),
    )


def compute_portfolio_greeks(
    open_positions: list[TrackedPosition],
    spot_by_symbol: dict[str, float] | None = None,
    spy_spot: float = 600.0,
) -> PortfolioGreeks:
    """Aggregate live Net Delta, SPY-weighted $ Delta, Gamma, Theta/hr, and Vega."""
    spots = spot_by_symbol or {}
    net_delta = 0.0
    spy_weighted_delta_usd = 0.0
    net_gamma = 0.0
    net_theta_day = 0.0
    net_vega = 0.0

    for pos in open_positions:
        if pos.status not in ("OPEN", "WORKING", "PARTIAL"):
            continue
        sym_spot = spots.get(pos.symbol.upper()) or pos.underlying_entry_price or spy_spot
        t_years = max(float(pos.dte), 0.35) / 365.0
        for leg in pos.legs:
            sign = 1.0 if leg.action.upper() == "BUY" else -1.0
            mult = leg.multiplier or 100
            if leg.delta != 0.0 and leg.implied_vol > 0:
                g = bs_price_and_greeks(sym_spot, leg.strike, t_years, leg.implied_vol, leg.right)
                delta = leg.delta
                gamma = g.gamma
                theta_d = g.theta
                vega = g.vega
            else:
                iv = leg.implied_vol if leg.implied_vol > 0.02 else 0.25
                g = bs_price_and_greeks(sym_spot, leg.strike, t_years, iv, leg.right)
                delta, gamma, theta_d, vega = g.delta, g.gamma, g.theta, g.vega

            pos_mult = sign * leg.ratio * mult * pos.quantity
            leg_delta = pos_mult * delta
            net_delta += leg_delta
            # Beta weight approximation: 1.0 for SPY, 1.15 for QQQ, 1.25 for high-beta single stocks
            beta = 1.0 if pos.symbol.upper() == "SPY" else (1.15 if pos.symbol.upper() == "QQQ" else 1.25)
            spy_weighted_delta_usd += leg_delta * sym_spot * beta
            net_gamma += pos_mult * gamma
            net_theta_day += pos_mult * theta_d
            net_vega += pos_mult * vega

    return PortfolioGreeks(
        net_delta=round(net_delta, 2),
        spy_beta_weighted_delta_usd=round(spy_weighted_delta_usd, 2),
        net_gamma=round(net_gamma, 3),
        net_theta_per_day_usd=round(net_theta_day, 2),
        net_theta_per_hour_usd=round(net_theta_day / 6.5, 2),
        net_vega_usd=round(net_vega, 2),
    )
