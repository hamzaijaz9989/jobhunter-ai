"""Keep only the post in the middle of a feed screenshot.

A LinkedIn window shows three columns: your profile and counters on the left, ads and news on the right
(an ad may itself say "See who's hiring"), and the feed in the centre, where the post you are looking at
sits between the end of the previous post and the start of the next one. Reading everything would mix
them up, so a capture keeps only:

1. the centre column: the left edge most feed lines share (lines near the middle of the window count
   more), and
2. the post card in the middle of the screen: cards are found from the screenshot itself (white or dark
   cards on the page background), and the card that covers the middle of the window wins; a card with
   hiring wording wins a tie.

When the picture has no cards (a snip of one post with Win+Shift+S, or a plain web page) everything in the
picture is kept. Nothing here uses the network; it only looks at the screenshot that is already in memory.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from app.services.recruiter_posts import HIRING

Line = dict[str, Any]
_TOL = 10  # colour distance that still counts as "the same" (JPEG noise, anti-aliasing)


def _close(a, b, tol: int = _TOL) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _column_left(lines: list[Line], width: int) -> float:
    """The left edge most text shares, weighted towards the middle of the window."""
    bins: Counter[int] = Counter()
    for ln in lines:
        cx = (ln["x0"] + ln["x1"]) / 2
        centrality = max(0.15, 1 - abs(cx - width / 2) / (width / 2))
        bins[int(ln["x0"] // 6)] += len(ln["text"]) * centrality
    best = bins.most_common(1)[0][0]
    # merge the neighbouring bin (an edge can straddle two bins)
    return min(ln["x0"] for ln in lines if int(ln["x0"] // 6) in (best - 1, best, best + 1))


def _cards(img, left: float, lines: list[Line]) -> tuple[list[tuple[int, int, int]], int | None]:
    """Post cards in the centre column as (top, bottom, right), and the cards' left edge."""
    w, h = img.size
    px = img.load()
    probe = int(left) - 5
    if probe < 3:
        return [], None
    col_rows = [int((ln["y0"] + ln["y1"]) / 2) for ln in lines if abs(ln["x0"] - left) < 8]
    if not col_rows:
        return [], None
    card = Counter(px[probe, y] for y in col_rows if 0 <= y < h).most_common(1)[0][0]
    # walk left from the text to the card's edge; the colour beyond it is the page background
    y = col_rows[len(col_rows) // 2]
    x = probe
    while x > 0 and _close(px[x, y], card):
        x -= 1
    card_left = x + 1
    if x <= 0:
        return [], None
    bg = px[max(0, x - 3), y]
    if _close(bg, card, 6):
        return [], None  # no visible cards (single snip or a plain page)
    # card rows = probe pixel is not page background; gaps of >= 4 background rows separate posts
    runs: list[tuple[int, int]] = []
    start, gap = None, 0
    for yy in range(h):
        if not _close(px[probe, yy], bg, 6):
            if start is None:
                start = yy
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= 4:
                runs.append((start, yy - gap))
                start, gap = None, 0
    if start is not None:
        runs.append((start, h - 1))
    out = []
    for top, bottom in runs:
        if bottom - top < 20:
            continue
        # right edge: walk along a text-free row near the top of this card
        yy, x = min(top + 6, bottom), probe
        while x < w - 1 and not _close(px[x, yy], bg, 6):
            x += 1
        if x - card_left > 0.9 * w:
            continue  # spans the whole window: the top navigation bar, not a post
        out.append((top, bottom, x))
    return out, card_left


def center_post(img, lines: list[Line]) -> tuple[list[Line], dict[str, Any]]:
    """The lines of the post in the middle of the screenshot, plus how it was chosen."""
    if len(lines) < 3:
        return lines, {"mode": "all"}
    img = img.convert("RGB")
    w, h = img.size
    left = _column_left(lines, w)
    runs, lo = _cards(img, left, lines)
    if not runs or lo is None:
        return lines, {"mode": "all", "column_left": left}
    band = (h * 0.25, h * 0.75)
    best, best_score, best_lines = None, -1.0, []
    for top, bottom, hi in runs:
        mine = [ln for ln in lines if ln["x0"] >= lo - 2 and ln["x1"] <= hi + 2
                and top <= (ln["y0"] + ln["y1"]) / 2 <= bottom]
        if not mine:
            continue
        text = " ".join(ln["text"] for ln in mine)
        overlap = max(0.0, min(bottom, band[1]) - max(top, band[0])) / (band[1] - band[0])
        score = overlap * 2 + (1.0 if HIRING.search(text) else 0) + min(len(text), 800) / 1600
        if score > best_score:
            best, best_score, best_lines = (top, bottom, hi), score, mine
    if best is None:
        return lines, {"mode": "all", "column_left": left}
    best_lines.sort(key=lambda ln: (round(ln["y0"] / 4), ln["x0"]))
    return best_lines, {"mode": "card", "column_left": left, "card": (lo, best[0], best[2], best[1]), "cards": len(runs)}
