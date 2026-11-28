"""What the strategies know about the market at each snapshot minute (Phase 5).

``SignalStore.at(t)`` returns the ``btc_usdc`` index, the 30- and 7-day ATM implied vol of the
BTC_USDC surface, the 30- and 7-day realised vol, the 20-day average of the daily closes and the
global data-quality flags. Everything is read through ``MarketDataView(as_of=t)``.

- The implied vols are Phase 3's surface values (``optlab.volatility.surface``): the same
  forwards, smiles and interpolation, but only the expiries around each tenor are fitted. A test
  checks they are the same numbers.
- Realised vol and the average use the same daily closes: our 08:00 UTC index snapshot, else
  Deribit's 08:00 delivery price (``docs/formulas.md``). The average is the mean of the last 20
  closes known at the minute (Damian, 27 Nov 2026).

``precompute`` works out every minute of exported days once, in parallel, and caches the rows
under ``<data>/signals/``. A day's cache is used only while its inputs are unchanged: the code
version, the settings, and the dataset version of that day and every day before it.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, MS_PER_MINUTE, ms_to_datetime
from optlab.domain.market import Book
from optlab.market_data.flags import global_flags
from optlab.market_data.quality import QualityConfig
from optlab.market_data.view import MarketDataSource, MarketDataView, ParquetSource
from optlab.volatility import chain as ch
from optlab.volatility.forward import expiry_forwards
from optlab.volatility.realised import (
    CLOSE_HOUR_UTC,
    DailyClose,
    close_ms,
    closes_known_at,
    merge_closes,
    realised_vol,
)
from optlab.volatility.smile import fit_smile, smile_points
from optlab.volatility.surface import YEAR_MS, SurfaceConfig, interpolate_tenor

SIGNALS_VERSION = "1"  # bump when a row's calculation changes
CACHE_FOLDER = "signals"


@dataclass(frozen=True)
class SignalSpec:
    iv_days: int = 30
    short_iv_days: int = 7
    rv_returns: int = 30
    short_rv_returns: int = 7
    trend_days: int = 20


@dataclass(frozen=True, slots=True)
class SignalRow:
    ts_ms: int
    index: float | None  # btc_usdc
    atm_iv_30d: float | None
    atm_iv_7d: float | None
    rv_30d: float | None
    rv_30d_delivery: int  # of the closes behind rv_30d, how many were delivery prices
    rv_7d: float | None
    average: float | None  # mean of the last daily closes (the trend filter)
    flags: tuple[str, ...]  # global data-quality flags at the minute


def atm_ivs(
    chain: pd.DataFrame,
    futures: pd.DataFrame,
    book: Book,
    ts_ms: int,
    index_price: float | None,
    tenors: Sequence[int],
    config: SurfaceConfig = SurfaceConfig(),  # noqa: B008 (frozen, safe as a default)
) -> dict[int, float | None]:
    """ATM implied vol at each tenor (days), as ``build_surface`` would give it."""
    live = chain.loc[chain["expiry_ms"] > ts_ms]
    if live.empty:
        return dict.fromkeys(tenors)
    groups = {int(e): g for e, g in live.groupby("expiry_ms")}
    expiries = sorted(groups)
    fitted: dict[int, tuple[float, float] | None] = {}

    def node(expiry: int) -> tuple[float, float] | None:
        """(tau, ATM IV) of one expiry if it counts for the tenors."""
        if expiry not in fitted:
            tau = (expiry - ts_ms) / YEAR_MS
            # One expiry's forward at a time: the others' put-call parity is never needed.
            forward = expiry_forwards(
                groups[expiry],
                futures,
                book,
                index_price=index_price,
                pairs=config.parity_pairs,
                max_spread=config.parity_max_spread,
            )[expiry].forward
            fitted[expiry] = None
            if tau * 365 * 24 >= config.min_tau_hours and forward is not None:
                points = smile_points(groups[expiry], forward, tau, book, config.smile)
                smile = fit_smile(
                    points, expiry_ms=expiry, tau=tau, forward=forward, config=config.smile
                )
                if smile is not None:
                    fitted[expiry] = (tau, float(smile.iv(0.0)))
        return fitted[expiry]

    out: dict[int, float | None] = {}
    for days in tenors:
        tau = days / 365
        split = sum(1 for e in expiries if (e - ts_ms) / YEAR_MS <= tau)
        below = next((n for e in reversed(expiries[:split]) if (n := node(e))), None)
        above = next((n for e in expiries[split:] if (n := node(e))), None)
        result = interpolate_tenor([n for n in (below, above) if n is not None], tau)
        out[days] = None if result is None else result[0]
    return out


def close_day(ts_ms: int) -> date:
    """The latest day whose 08:00 UTC close is at or before ``ts_ms``."""
    return ms_to_datetime(ts_ms - CLOSE_HOUR_UTC * MS_PER_HOUR).date()


def daily_closes(
    source: MarketDataSource, ts_ms: int, *, days: int = 31, index_name: str = "btc_usdc"
) -> list[DailyClose]:
    """The daily closes known at ``ts_ms``, for the last ``days`` days."""
    last = close_day(ts_ms)
    wanted = [last - timedelta(days=i) for i in range(days - 1, -1, -1)]
    own: dict[date, float] = {}
    for day in wanted:
        at = close_ms(day)
        ticks = source.underlying_ticks(at - MS_PER_MINUTE, at)
        if ticks.num_rows == 0:
            continue
        latest = pc.max(ticks.column("ts_ms")).as_py()
        row = ticks.filter(
            pc.and_(
                pc.equal(ticks.column("ts_ms"), latest),
                pc.equal(ticks.column("instrument_name"), index_name),
            )
        )
        price = row.column("index_price")[0].as_py() if row.num_rows else None
        if price is not None and price > 0:
            own[day] = float(price)
    delivery = {
        r["delivery_date"]: float(r["delivery_price"])
        for r in MarketDataView(source, ts_ms).delivery_prices().to_pylist()
        if r["index_name"] == index_name and wanted[0] <= r["delivery_date"] <= last
    }
    return closes_known_at(merge_closes(own, delivery), ts_ms)


def average_close(closes: Sequence[DailyClose], days: int) -> float | None:
    """Mean of the last ``days`` closes, which must be on consecutive days."""
    if days < 1 or len(closes) < days:
        return None
    window = closes[-days:]
    if any(b.day - a.day != timedelta(days=1) for a, b in pairwise(window)):
        return None
    return sum(c.price for c in window) / days


class SignalStore:
    """Signal rows by snapshot minute, computed on first use unless already cached."""

    def __init__(
        self,
        source: MarketDataSource,
        quality: QualityConfig,
        spec: SignalSpec = SignalSpec(),  # noqa: B008 (frozen, safe as a default)
        *,
        rows: Mapping[int, SignalRow] | None = None,
    ) -> None:
        self.source = source
        self.quality = quality
        self.spec = spec
        self._rows: dict[int, SignalRow] = dict(rows or {})
        self._closes: tuple[tuple[date, int], list[DailyClose]] | None = None

    @property
    def rows(self) -> Mapping[int, SignalRow]:
        """Every row held, in the order they were given or computed."""
        return self._rows

    def minutes(self, start_ms: int, end_ms: int) -> list[int]:
        """The recorded snapshot minutes in ``[start_ms, end_ms]``."""
        return self.source.snapshot_times(start_ms, end_ms)

    def at(self, ts_ms: int) -> SignalRow:
        row = self._rows.get(ts_ms)
        if row is None:
            row = self._rows[ts_ms] = self._compute(ts_ms)
        return row

    def _closes_at(self, view: MarketDataView) -> list[DailyClose]:
        """Reloaded when a new day's close or a new delivery price becomes known."""
        key = (close_day(view.as_of), view.delivery_prices().num_rows)
        if self._closes is None or self._closes[0] != key:
            days = max(self.spec.rv_returns + 1, self.spec.trend_days)
            self._closes = (key, daily_closes(self.source, view.as_of, days=days))
        return self._closes[1]

    def _compute(self, ts_ms: int) -> SignalRow:
        spec = self.spec
        view = MarketDataView(self.source, ts_ms)
        quotes = view.option_chain()
        quotes = quotes.filter(pc.equal(quotes.column("currency"), "USDC"))
        ticks = view.underlyings()
        instruments = view.instruments()
        instruments = instruments.filter(pc.equal(instruments.column("book"), Book.LINEAR.value))
        index = ch.index_price(ticks, Book.LINEAR) if ticks.num_rows else None
        ivs: dict[int, float | None] = dict.fromkeys((spec.iv_days, spec.short_iv_days))
        if quotes.num_rows:
            ivs = atm_ivs(
                ch.option_chain(quotes, instruments, Book.LINEAR),
                ch.futures(ticks, instruments, Book.LINEAR),
                Book.LINEAR,
                ts_ms,
                index,
                (spec.iv_days, spec.short_iv_days),
            )
        closes = self._closes_at(view)
        recent = bool(closes) and closes[-1].day >= close_day(ts_ms) - timedelta(days=1)
        rv = realised_vol(closes, spec.rv_returns) if recent else None
        short_rv = realised_vol(closes, spec.short_rv_returns) if recent else None
        return SignalRow(
            ts_ms=ts_ms,
            index=index,
            atm_iv_30d=ivs[spec.iv_days],
            atm_iv_7d=ivs[spec.short_iv_days],
            rv_30d=None if rv is None else rv.vol,
            rv_30d_delivery=0 if rv is None else rv.from_delivery,
            rv_7d=None if short_rv is None else short_rv.vol,
            average=average_close(closes, spec.trend_days) if recent else None,
            flags=global_flags(view, self.quality),
        )


# ------------------------------------------------------------------------------------ cache

_SCHEMA = pa.schema(
    [
        ("ts_ms", pa.int64()),
        ("index", pa.float64()),
        ("atm_iv_30d", pa.float64()),
        ("atm_iv_7d", pa.float64()),
        ("rv_30d", pa.float64()),
        ("rv_30d_delivery", pa.int32()),
        ("rv_7d", pa.float64()),
        ("average", pa.float64()),
        ("flags", pa.list_(pa.string())),
    ]
)


def save_rows(path: Path, rows: Sequence[SignalRow], key: str = "") -> None:
    data = [{**asdict(r), "flags": list(r.flags)} for r in rows]
    table = pa.Table.from_pylist(data, schema=_SCHEMA).replace_schema_metadata({"key": key})
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    pq.write_table(table, part, compression="zstd")
    part.replace(path)


def load_rows(path: Path) -> dict[int, SignalRow]:
    out = {}
    for r in pq.read_table(path).to_pylist():
        out[r["ts_ms"]] = SignalRow(**{**r, "flags": tuple(r["flags"])})
    return out


def _cached_key(path: Path) -> str | None:
    if not path.is_file():
        return None
    metadata = pq.read_schema(path).metadata or {}
    return str(metadata.get(b"key", b"").decode())


def cache_key(versions: Mapping[date, str], day: date, quality: QualityConfig,
              spec: SignalSpec) -> str:  # fmt: skip
    """Everything a day's rows depend on."""
    inputs = {
        "code": SIGNALS_VERSION,
        "spec": asdict(spec),
        "quality": quality.version(),
        "data": [[d.isoformat(), v] for d, v in sorted(versions.items()) if d <= day],
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def day_path(data_dir: Path, day: date) -> Path:
    return data_dir / CACHE_FOLDER / f"date={day.isoformat()}.parquet"


def _compute_day(data_dir: Path, day: date, quality: QualityConfig, spec: SignalSpec,
                 key: str) -> int:  # fmt: skip
    source = ParquetSource.from_data_dir(data_dir, cache_days=2)
    store = SignalStore(source, quality, spec)
    start = int((day - date(1970, 1, 1)).days) * MS_PER_DAY
    rows = [store.at(t) for t in store.minutes(start, start + MS_PER_DAY - 1)]
    save_rows(day_path(data_dir, day), rows, key)
    return len(rows)


def precompute(
    data_dir: Path,
    quality: QualityConfig,
    spec: SignalSpec = SignalSpec(),  # noqa: B008 (frozen, safe as a default)
    *,
    days: Sequence[date] | None = None,
    workers: int = 3,
) -> dict[int, SignalRow]:
    """Rows for every snapshot minute of the exported days, computing only what is not cached."""
    source = ParquetSource.from_data_dir(data_dir)
    listed = source.days()
    wanted = [d for d in listed if days is None or d in set(days)]
    if not wanted:
        return {}
    versions = source.dataset_versions(listed[0], listed[-1])
    keys = {d: cache_key(versions, d, quality, spec) for d in wanted}
    todo = [d for d in wanted if _cached_key(day_path(data_dir, d)) != keys[d]]
    if todo and workers > 1:
        with ProcessPoolExecutor(max_workers=min(workers, len(todo))) as pool:
            jobs = [pool.submit(_compute_day, data_dir, d, quality, spec, keys[d]) for d in todo]
            for job in jobs:
                job.result()
    else:
        for d in todo:
            _compute_day(data_dir, d, quality, spec, keys[d])
    out: dict[int, SignalRow] = {}
    for d in wanted:
        out.update(load_rows(day_path(data_dir, d)))
    return out
