#!/usr/bin/env python3
"""On -4014, jump the stop-limit gap. After two rejects, bank a green trade."""
import os
import re
import shutil
import py_compile

TARGET = "main.py"
BACKUP = "main.py.bak_gap4014"
MARK = "gap4014"

OLD_RETRY = """            if attempt < 4 and "-4014" in str(e) and lim_d > tick_d:
                lim_d = (lim_d - tick_d) if side == "BUY" else (lim_d + tick_d)
                logger.info(f"📏 tick retry {symbol} | trigger={trig_s} limit={format(lim_d, 'f')}")
                continue
"""

NEW_RETRY = """            if attempt < 4 and "-4014" in str(e) and trig_d > tick_d:
                jump = max(tick_d * 5, (trig_d * Decimal("0.0025")).quantize(tick_d, rounding=ROUND_UP))
                if jump < tick_d:
                    jump = tick_d
                lim_d = (lim_d - jump) if side == "BUY" else (lim_d + jump)
                if lim_d <= 0:
                    lim_d = tick_d
                if side == "BUY":
                    lim_d = lim_d.quantize(tick_d, rounding=ROUND_DOWN)
                    if lim_d >= trig_d:
                        lim_d = trig_d - tick_d
                else:
                    lim_d = lim_d.quantize(tick_d, rounding=ROUND_UP)
                    if lim_d <= trig_d:
                        lim_d = trig_d + tick_d
                logger.info(
                    f"📏 gap retry {symbol} | trigger={trig_s} limit={format(lim_d, 'f')} jump={format(jump, 'f')}"
                )
                continue
"""

HELPER = '''
async def _bank_rejected_lock(symbol: str, trade: dict, side: str, current_r: float, label: str) -> None:
    """Stop could not be moved. Bank the trade only while it is still green."""
    if float(current_r) <= 0:
        return
    if not mark_exit_inflight(symbol):
        return
    try:
        live_qty = await get_current_position_qty(symbol)
        if live_qty > 0.0001:
            await cancel_existing_exit_orders(symbol)
            await safe_place_order(
                symbol, "SELL" if side == "BUY" else "BUY", "MARKET",
                quantity=live_qty, reduceOnly=True,
            )
        closed_r = await estimate_closed_r(symbol, trade, float(current_r))
        for trades in active_trades.values():
            trades.pop(symbol, None)
        clear_symbol_occupancy(symbol, force=True, reason="LOCK_REJECT")
        update_online_adaptation(closed_r, str(trade.get("strategy") or ""), trade=trade)
        logger.info(f"⚡ Lock reject close {symbol} | {label} | R={closed_r:.2f}")
        await send_telegram(f"⚡ Lock reject close {symbol} | {label} | R={closed_r:.2f}")
    except Exception as e:
        logger.warning(f"Lock reject close {symbol}: {e}")
    finally:
        clear_exit_inflight(symbol)


'''


def fail(msg):
    shutil.copy2(BACKUP, TARGET)
    print(msg)
    print(f"restored from {BACKUP} — bot file was not changed")


def swap_skip(text, seconds, warning, counter, label):
    pat = re.compile(
        r"([ \t]*)trade\[\"sl_replace_cooldown_until\"\] = now_utc\(\) \+ timedelta\(seconds="
        + str(seconds)
        + r"\)\n\1logger\.warning\(f\""
        + re.escape(warning)
        + r"\"\)"
    )
    found = list(pat.finditer(text))
    if len(found) != 1:
        return None, len(found)
    ind = found[0].group(1)
    inner = ind + "    "
    repl = (
        f"{ind}trade[\"{counter}\"] = int(trade.get(\"{counter}\") or 0) + 1\n"
        f"{ind}if int(trade[\"{counter}\"]) >= 2 and float(current_r) > 0:\n"
        f"{inner}await _bank_rejected_lock(symbol, trade, side, float(current_r), \"{label}\")\n"
        f"{ind}else:\n"
        f"{inner}trade[\"sl_replace_cooldown_until\"] = now_utc() + timedelta(seconds={seconds})\n"
        f"{inner}logger.warning(f\"{warning}\")"
    )
    return pat.sub(repl, text, count=1), 1


def main():
    if not os.path.exists(TARGET):
        print(f"STOPPED missing {TARGET}")
        return
    shutil.copy2(TARGET, BACKUP)
    text = open(TARGET, encoding="utf-8").read().replace("\r\n", "\n").replace("\r", "\n")
    if MARK in text:
        fail("STOPPED gap4014 is already in this file")
        return
    if text.count(OLD_RETRY) != 1:
        fail(f"STOPPED retry count={text.count(OLD_RETRY)}")
        return
    text = text.replace(OLD_RETRY, NEW_RETRY, 1)
    text, n_profit = swap_skip(
        text, 20,
        "⚠️ Profit lock skipped {symbol} — retry in 20s",
        "_plock_reject", "profit lock",
    )
    if text is None:
        fail(f"STOPPED profit-lock count={n_profit}")
        return
    text, n_daily = swap_skip(
        text, 45,
        "⚠️ Daily entry skipped {symbol} — retry in 45s",
        "_dentry_reject", "daily entry",
    )
    if text is None:
        fail(f"STOPPED daily-entry count={n_daily}")
        return
    anchor = "async def lock_open_profit("
    if text.count(anchor) != 1:
        fail(f"STOPPED helper anchor count={text.count(anchor)}")
        return
    text = text.replace(anchor, HELPER + anchor, 1)
    text = text.replace(NEW_RETRY, NEW_RETRY + "\n", 1)  # keep a unique mark nearby
    if MARK not in text:
        # the word gap4014 is not in the code yet; stamp a comment once
        text = text.replace(
            "📏 gap retry",
            "📏 gap4014 retry",
            1,
        )
    open(TARGET, "w", encoding="utf-8").write(text)
    try:
        py_compile.compile(TARGET, doraise=True)
    except Exception as e:
        fail(f"STOPPED compile: {e}")
        return
    print("DONE pieces=3")
    print(f"backup={BACKUP}")


if __name__ == "__main__":
    main()
