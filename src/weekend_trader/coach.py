"""Automated Trade Coach: A-D post-trade autopsy with concrete coaching tips."""

from __future__ import annotations

import json

from .models import SETUP_RANGE, WeekendPosition


def grade_trade(pos: WeekendPosition, fee_warn_pct: float = 20.0) -> tuple[str, float, list[str]]:
    ctx = json.loads(pos.entry_context_json or "{}")
    tips: list[str] = []
    is_range = pos.setup == SETUP_RANGE

    # 1. Higher-timeframe alignment (25)
    bias = ctx.get("mtf_bias", "NEUTRAL")
    if bias == pos.side:
        align = 25.0
        tips.append(f"✓ Traded with the 15m trend ({bias}).")
    elif bias == "NEUTRAL":
        align = 15.0
        tips.append("~ 15m trend was neutral — fine for scalps, but expect less follow-through.")
    else:
        align = 15.0 if is_range else 5.0
        if not is_range:
            tips.append(f"✗ Fought the 15m trend ({bias}). Enable the MTF filter or wait for alignment.")

    # 2. Fee drag (25)
    drag = float(ctx.get("fee_drag_pct", 0.0))
    if drag <= 10:
        fee_score = 25.0
    elif drag <= fee_warn_pct:
        fee_score = 18.0
    elif drag <= 35:
        fee_score = 10.0
        tips.append(f"✗ Fees consumed {drag:.0f}% of 1R. Use a wider stop/target, maker orders, or a lower-fee venue.")
    else:
        fee_score = 3.0
        tips.append(f"✗ Fees consumed {drag:.0f}% of 1R — this trade structure has a negative edge after costs.")

    # 3. Entry chase (25)
    atr = float(ctx.get("atr", 0.0)) or 0.0
    vwap = float(ctx.get("vwap", 0.0)) or 0.0
    dist_atr = abs(pos.entry_price - vwap) / atr if atr > 0 and vwap > 0 else 0.0
    if is_range:
        chase = 25.0 if dist_atr >= 1.5 else 15.0
        if dist_atr < 1.5:
            tips.append("~ Mean-reversion entry was not very stretched from VWAP; edge improves at ±2σ.")
    elif dist_atr <= 1.0:
        chase = 25.0
    elif dist_atr <= 1.5:
        chase = 18.0
    elif dist_atr <= 2.5:
        chase = 10.0
        tips.append(f"✗ Entry was {dist_atr:.1f} ATR from VWAP — you chased. Wait for a pullback.")
    else:
        chase = 4.0
        tips.append(f"✗ Entry was {dist_atr:.1f} ATR extended from VWAP — late, low-odds chase.")

    # 4. Trade management via MAE / MFE (25)
    r = pos.realized_r or 0.0
    mfe, mae = pos.mfe_r, pos.mae_r
    if r <= -1.2:
        mgmt = 6.0
        tips.append(f"✗ Lost {r:.2f}R (worse than -1R): slippage past the stop or a moved stop. Keep stops hard.")
    elif r < 0 and mfe >= 1.0:
        mgmt = 8.0
        tips.append(f"✗ Was up +{mfe:.2f}R and still closed red. Move stop to breakeven at +1R or scale 50%.")
    elif r < 0:
        mgmt = 20.0 if r <= -0.8 else 18.0
        tips.append("✓ Clean, controlled loss — you respected the plan." if r <= -0.8 else "~ Cut early before the stop; fine if the thesis broke.")
    elif mfe > 0 and r >= 0.8 * mfe:
        mgmt = 25.0
        tips.append(f"✓ Captured {r:.2f}R of a {mfe:.2f}R move — excellent exit.")
    elif mfe > 0 and r < 0.5 * mfe:
        mgmt = 14.0
        tips.append(f"~ Exited at {r:.2f}R but trade reached +{mfe:.2f}R. Consider a trailing stop or 50% scale-out.")
    else:
        mgmt = 20.0
    if mae <= -0.8 and r > 0:
        tips.append(f"~ Heat reached {mae:.2f}R before working — entry timing could be tighter.")

    score = align + fee_score + chase + mgmt
    grade = "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D"
    return grade, round(score, 1), tips
