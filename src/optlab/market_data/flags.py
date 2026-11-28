"""The data-quality checks at one snapshot minute, from what is known at that minute.

The v1 rule is "no entry while any data-quality flag is active". The hourly checks
(``optlab.market_data.quality``) run after the hour, so a decision at t cannot use them; these
are the same checks, with the same thresholds (``configs/data_quality.yaml``), computed from data
at or before t only. A test runs both on one damaged market and compares them minute by minute.

Damian's scope rule (15 Nov 2026):

- **global** flags (``global_flags``: a missing or partial snapshot, a missing, old or frozen
  index) block every entry;
- an **option's** flag (``option_flags``) blocks only spreads using that option;
- a flag on an **expiry's future** (``future_flags``: the same instrument checks, plus a missing
  mark) blocks that expiry.

A book with one side only is not a data fault: the liquidity rule deals with it.
"""

from collections.abc import Iterable

import pyarrow as pa
import pyarrow.compute as pc

from optlab.domain.clock import MS_PER_DAY, MS_PER_MINUTE, floor_ms
from optlab.market_data.quality import (
    CROSSED,
    EMPTY,
    IV_OUTLIER,
    MISSING,
    PARTIAL,
    STALE_INDEX,
    STALE_QUOTE,
    QualityConfig,
)
from optlab.market_data.view import MarketDataView
from optlab.simulator.market import Quote, option_quotes

FUTURE_MISSING = "missing"


def quotes_by_name(chain: pa.Table) -> dict[str, Quote]:
    """The rows of an option chain as ``Quote`` objects."""
    return dict(option_quotes(chain))


def global_flags(view: MarketDataView, config: QualityConfig) -> tuple[str, ...]:
    """The global findings true at the view's minute: names as the hourly checks use them."""
    minute = floor_ms(view.as_of, MS_PER_MINUTE)
    ts = view.snapshot_ms()
    if ts is None or ts < minute:
        return (MISSING,)
    out: list[str] = []
    rows = view.option_chain().num_rows
    listed = _listed_options(view.instruments(), ts)
    if listed and rows < config.partial_snapshot_fraction * listed:
        out.append(PARTIAL)
    out.extend(f"{STALE_INDEX}:{name}" for name in _stale_indexes(view, ts, config))
    return tuple(out)


def _listed_options(instruments: pa.Table, ts_ms: int) -> int:
    live = pc.and_(
        pc.equal(instruments.column("kind"), "option"),
        pc.greater_equal(instruments.column("expiry_ms"), ts_ms),
    )
    return int(pc.sum(live).as_py() or 0)


def _stale_indexes(view: MarketDataView, ts_ms: int, config: QualityConfig) -> list[str]:
    flat = config.index_flat_minutes
    history = view.underlying_history(ts_ms - (flat - 1) * MS_PER_MINUTE)
    out: list[str] = []
    for name in config.indexes:
        rows = history.filter(pc.equal(history.column("instrument_name"), name))
        times = rows.column("ts_ms").to_pylist()
        prices = rows.column("index_price").to_pylist()
        ticks = rows.column("exchange_ts_ms").to_pylist()
        if not times or times[-1] != ts_ms:
            out.append(name)
            continue
        old = ts_ms - ticks[-1] > config.index_stale_s * 1000
        frozen = len(times) >= flat and all(
            times[-i] == ts_ms - (i - 1) * MS_PER_MINUTE and prices[-i] == prices[-1]
            for i in range(1, flat + 1)
        )
        if old or frozen:
            out.append(name)
    return out


def previous_ivs(view: MarketDataView, names: Iterable[str], ts_ms: int) -> dict[str, float]:
    """Each option's mark IV one minute before ``ts_ms`` (absent if there is no row)."""
    before = view.source.option_quotes(ts_ms - MS_PER_MINUTE, ts_ms - MS_PER_MINUTE)
    wanted = pa.array(sorted(set(names)), pa.string())
    before = before.filter(pc.is_in(before.column("instrument_name"), value_set=wanted))
    pairs = zip(
        before.column("instrument_name").to_pylist(),
        before.column("mark_iv").to_pylist(),
        strict=True,
    )
    return {n: iv for n, iv in pairs if iv is not None}


def _book_flags(quote: Quote, ts_ms: int, config: QualityConfig) -> list[str]:
    out: list[str] = []
    if quote.bid is not None and quote.ask is not None and quote.bid >= quote.ask:
        out.append(CROSSED)
    if quote.bid is None and quote.ask is None:
        out.append(EMPTY)
    if quote.exchange_ts_ms is None or ts_ms - quote.exchange_ts_ms > config.stale_quote_s * 1000:
        out.append(STALE_QUOTE)
    return out


def option_flags(
    quote: Quote, expiry_ms: int, ts_ms: int, previous_iv: float | None, config: QualityConfig
) -> tuple[str, ...]:
    """The instrument findings for one option at ``ts_ms``."""
    out = _book_flags(quote, ts_ms, config)
    iv = quote.mark_iv
    outside = iv is None or not config.iv_min <= iv <= config.iv_max
    jumped = (
        iv is not None
        and previous_iv is not None
        and abs(iv - previous_iv) > config.iv_jump
        and expiry_ms - ts_ms >= round(config.iv_jump_min_days * MS_PER_DAY)
    )
    if outside or jumped:
        out.append(IV_OUTLIER)
    return tuple(out)


def future_flags(quote: Quote | None, ts_ms: int, config: QualityConfig) -> tuple[str, ...]:
    """The findings for an expiry's dated future at ``ts_ms``."""
    if quote is None or quote.mark is None:
        return (FUTURE_MISSING,)
    return tuple(_book_flags(quote, ts_ms, config))
