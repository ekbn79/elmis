"""Minimal GS1 element string parser for DataMatrix / GS1-128 scans on medicine packs.

Supports AI 01 (GTIN), 10 (batch), 17 (expiry YYMMDD), 21 (serial), in both
bracketed "(01)...(17)...(10)..." and raw FNC1-separated form (GS = \\x1d).
"""
import re
from datetime import date

FIXED = {"01": 14, "17": 6}
VARIABLE = {"10", "21"}


def _expiry(yymmdd: str) -> date:
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
    year = 2000 + yy
    if dd == 0:  # GS1: day 00 means last day of month
        import calendar
        dd = calendar.monthrange(year, mm)[1]
    return date(year, mm, dd)


def parse(code: str) -> dict:
    out: dict = {}
    if "(" in code:
        for ai, val in re.findall(r"\((\d{2})\)([^(]+)", code):
            out[ai] = val.strip()
    else:
        s = code.replace("]d2", "").replace("]C1", "")
        i = 0
        while i < len(s):
            ai = s[i:i + 2]
            i += 2
            if ai in FIXED:
                out[ai] = s[i:i + FIXED[ai]]
                i += FIXED[ai]
            elif ai in VARIABLE:
                end = s.find("\x1d", i)
                end = len(s) if end == -1 else end
                out[ai] = s[i:end]
                i = end + 1
            else:
                break
    result = {}
    if "01" in out:
        result["gtin"] = out["01"]
    if "10" in out:
        result["batch_number"] = out["10"]
    if "17" in out:
        result["expiry_date"] = _expiry(out["17"])
    if "21" in out:
        result["serial"] = out["21"]
    return result
