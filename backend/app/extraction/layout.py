"""Reading-order reconstruction from positioned words (text layer or OCR).

Algorithm (a constrained recursive XY-cut):

1. Split the region into horizontal *bands* at unusually large vertical gaps.
2. Inside a band, look for vertical *gutters* (x-ranges no word crosses).
   * exactly one gutter with >= 2 text lines on each side and prose-like content on both
     sides  -> a two-column layout (e.g. "SUPPLIER / BILLED FROM" beside
     "REFERENCE / DISPATCH"): read the left column fully, then the right one (recursively);
   * several gutters -> an aligned table: keep each visual row as one line so a row's
     cells stay together;
   * otherwise -> ordinary text block.
3. Lines are formed by vertical overlap and split into *cells* at wide horizontal gaps.

The same code serves text-layer and OCR words, so downstream parsers see one structure.
"""
from __future__ import annotations

import statistics

from app.extraction.models import Block, Cell, Line, Word
from app.extraction.values import parse_amount

_MAX_DEPTH = 6


class _Ids:
    def __init__(self, page_no: int):
        self.page_no = page_no
        self.blocks = 0
        self.lines = 0

    def block(self) -> str:
        self.blocks += 1
        return f"p{self.page_no}b{self.blocks}"

    def line(self) -> str:
        self.lines += 1
        return f"p{self.page_no}l{self.lines}"


def _intervals(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Union of 1-D intervals, sorted."""
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def group_lines(words: list[Word]) -> list[list[Word]]:
    """Group words into visual lines by vertical overlap; words sorted left-to-right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.cy, w.x0)):
        best, best_ov = None, 0.0
        for row in rows[-4:]:  # only recent rows can overlap a word sorted by centre
            y0 = statistics.median(x.y0 for x in row)
            y1 = statistics.median(x.y1 for x in row)
            ov = min(y1, w.y1) - max(y0, w.y0)
            need = 0.5 * min(y1 - y0, w.h)
            if ov >= need and ov > best_ov:
                best, best_ov = row, ov
        if best is None:
            rows.append([w])
        else:
            best.append(w)
    for row in rows:
        row.sort(key=lambda w: w.x0)
    rows.sort(key=lambda r: min(w.y0 for w in r))
    return rows


def split_cells(words: list[Word], gap: float) -> list[Cell]:
    cells: list[list[Word]] = []
    for w in words:
        if cells and w.x0 - cells[-1][-1].x1 <= gap:
            cells[-1].append(w)
        else:
            cells.append([w])
    return [Cell(c) for c in cells]


def _is_numeric_side(words: list[Word]) -> bool:
    toks = [w.text for w in words]
    nums = sum(1 for t in toks if parse_amount(t) is not None)
    return nums >= 0.6 * len(toks)


class LayoutBuilder:
    def __init__(self, page_no: int, page_width: float):
        self.ids = _Ids(page_no)
        self.page_no = page_no
        self.page_width = page_width
        self.med_h = 10.0

    def build(self, words: list[Word]) -> list[Block]:
        words = [w for w in words if w.text.strip()]
        if not words:
            return []
        self.med_h = statistics.median(w.h for w in words) or 10.0
        blocks: list[Block] = []
        self._cut(words, 0, blocks)
        return blocks

    # ------------------------------------------------------------------ recursion
    def _cut(self, words: list[Word], depth: int, out: list[Block]) -> None:
        for band in self._bands(words):
            cols = self._two_columns(band) if depth < _MAX_DEPTH else None
            if cols:
                left, right = cols
                self._cut(left, depth + 1, out)
                self._cut(right, depth + 1, out)
            else:
                self._emit_band(band, out)

    def _bands(self, words: list[Word]) -> list[list[Word]]:
        ivs = _intervals([(w.y0, w.y1) for w in words])
        if len(ivs) <= 1:
            return [words]
        gaps = [ivs[i + 1][0] - ivs[i][1] for i in range(len(ivs) - 1)]
        typical = statistics.median(gaps)
        threshold = max(1.6 * self.med_h, 2.2 * typical)
        cuts = [ivs[i][1] for i, g in enumerate(gaps) if g > threshold]
        if not cuts:
            return [words]
        bands: list[list[Word]] = [[] for _ in range(len(cuts) + 1)]
        for w in words:
            idx = sum(1 for c in cuts if w.cy > c)
            bands[idx].append(w)
        return [b for b in bands if b]

    def _two_columns(self, words: list[Word]) -> tuple[list[Word], list[Word]] | None:
        x_ivs = _intervals([(w.x0, w.x1) for w in words])
        min_gutter = max(2.0 * self.med_h, 0.025 * self.page_width)
        gutters = [(x_ivs[i][1], x_ivs[i + 1][0]) for i in range(len(x_ivs) - 1)
                   if x_ivs[i + 1][0] - x_ivs[i][1] >= min_gutter]
        if len(gutters) != 1:
            return None
        split = (gutters[0][0] + gutters[0][1]) / 2
        left = [w for w in words if w.cx < split]
        right = [w for w in words if w.cx >= split]
        if len(group_lines(left)) < 2 or len(group_lines(right)) < 2:
            return None
        if _is_numeric_side(left) or _is_numeric_side(right):
            return None  # label | value list, keep rows together
        return left, right

    def _emit_band(self, words: list[Word], out: list[Block]) -> None:
        """Emit a band that has no clean global gutter.

        A band can still contain a *local* two-column run (``SUPPLIER`` beside ``BILL TO``)
        when a full-width line (e.g. a date strip) sits too close above it to be cut off.
        Such runs - consecutive rows sharing one wide gap, prose on both sides - are split
        into a left and a right block; everything else stays row-ordered.
        """
        rows = group_lines(words)
        pending: list[list[Word]] = []
        i = 0
        while i < len(rows):
            run = self._column_run(rows, i)
            if run is None:
                pending.append(rows[i])
                i += 1
                continue
            end, split = run
            if pending:
                out.append(self._block([w for r in pending for w in r]))
                pending = []
            run_words = [w for r in rows[i:end] for w in r]
            out.append(self._block([w for w in run_words if w.cx < split]))
            out.append(self._block([w for w in run_words if w.cx >= split]))
            i = end
        if pending:
            out.append(self._block([w for r in pending for w in r]))

    def _row_gaps(self, row: list[Word]) -> list[tuple[float, float]]:
        min_gutter = max(2.0 * self.med_h, 0.025 * self.page_width)
        return [(a.x1, b.x0) for a, b in zip(row, row[1:], strict=False) if b.x0 - a.x1 >= min_gutter]

    def _column_run(self, rows: list[list[Word]], i: int) -> tuple[int, float] | None:
        gaps = self._row_gaps(rows[i])
        if len(gaps) != 1:
            return None
        lo, hi = gaps[0]
        two_cell_rows, end = 1, i + 1
        last_two = i + 1
        while end < len(rows):
            row = rows[end]
            g = self._row_gaps(row)
            if len(g) == 1 and min(hi, g[0][1]) - max(lo, g[0][0]) > 0:
                lo, hi = max(lo, g[0][0]), min(hi, g[0][1])
                two_cell_rows += 1
                last_two = end + 1
            elif not g and (max(w.x1 for w in row) <= lo or min(w.x0 for w in row) >= hi):
                pass  # one-sided row (a column ran longer); kept only if the run continues
            else:
                break
            end += 1
        if two_cell_rows < 2:
            return None
        split = (lo + hi) / 2
        run_words = [w for r in rows[i:last_two] for w in r]
        left = [w for w in run_words if w.cx < split]
        right = [w for w in run_words if w.cx >= split]
        if _is_numeric_side(left) or _is_numeric_side(right):
            return None
        return last_two, split

    def _block(self, words: list[Word]) -> Block:
        lines = []
        for row in group_lines(words):
            h = statistics.median(w.h for w in row)
            lines.append(Line(id=self.ids.line(), words=row,
                              cells=split_cells(row, gap=max(1.1 * h, 0.012 * self.page_width)),
                              page_no=self.page_no))
        return Block(id=self.ids.block(), lines=lines)


def build_blocks(words: list[Word], page_no: int, page_width: float) -> list[Block]:
    return LayoutBuilder(page_no, page_width).build(words)
