"""``optlab-paper testnet-check``: is the testnet key and account usable, before a run starts.

Without flags it only reads: permissions, the USDC account, positions and open orders.

``--roundtrip`` sends one 0.01 BTC call spread to testnet at testnet's own prices through the
same code as the service (combo, then legs), closes it again and shows every order and trade.
Not while a paper run is active (the hourly check would call it a mismatch).

``--resting`` leaves one 0.01 BTC buy order far below the market, for the kill-switch test.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from optlab.config import Settings
from optlab.domain.clock import MS_PER_DAY, MS_PER_MINUTE, ms_to_datetime
from optlab.execution.copier import Copier, CopyMinute, MemoryCopyStore, expiry_of
from optlab.execution.reconcile import reconcile
from optlab.execution.testnet import TestnetClient, is_option
from optlab.simulator.fees import load_fees

SIZE = Decimal("0.01")


@dataclass(frozen=True)
class Spread:
    short: str
    long: str
    quotes: dict[str, tuple[Decimal | None, Decimal | None]]


def _quotes(row: Mapping[str, Any]) -> tuple[Decimal | None, Decimal | None]:
    bid, ask = row.get("bid_price"), row.get("ask_price")
    return (
        None if not bid else Decimal(str(bid)),
        None if not ask else Decimal(str(ask)),
    )


def _two_sided(rows: list[Mapping[str, Any]], now_ms: int) -> list[Mapping[str, Any]]:
    """BTC_USDC calls 7 to 30 days away with both a bid and an ask, nearest expiry first."""
    out = [
        r for r in rows
        if is_option(str(r["instrument_name"]))
        and str(r["instrument_name"]).startswith("BTC_USDC-")
        and str(r["instrument_name"]).endswith("-C")
        and all(_quotes(r))
        and 7 <= (expiry_of(str(r["instrument_name"])) - now_ms) / MS_PER_DAY <= 30
    ]  # fmt: skip
    return sorted(out, key=lambda r: (expiry_of(str(r["instrument_name"])), _strike(r)))


def _strike(row: Mapping[str, Any]) -> Decimal:
    return Decimal(str(row["instrument_name"]).split("-")[2])


def pick_spread(rows: list[Mapping[str, Any]], now_ms: int) -> Spread | None:
    """A call spread a little above the market, both legs quoted on testnet."""
    calls = _two_sided(rows, now_ms)
    for first in calls:
        underlying = Decimal(str(first.get("underlying_price") or 0))
        if _strike(first) < underlying * Decimal("1.03"):
            continue
        expiry = expiry_of(str(first["instrument_name"]))
        for second in calls:
            name = str(second["instrument_name"])
            if expiry_of(name) == expiry and _strike(second) >= _strike(first) + 1000:
                short = str(first["instrument_name"])
                return Spread(short, name, {short: _quotes(first), name: _quotes(second)})
    return None


def check_testnet(
    client: TestnetClient,
    settings: Settings,
    config_dir: Path,
    *,
    roundtrip: bool,
    resting: bool,
    now_ms: int | None = None,
) -> int:
    import time

    now = now_ms if now_ms is not None else time.time_ns() // 1_000_000
    print(f"Signed in to Deribit TESTNET. Key permissions: {' '.join(client.scopes)}")
    account = client.account_summary()
    print(
        f"USDC account: equity {account.equity}, balance {account.balance}, initial margin "
        f"{account.initial_margin}, margin model {account.margin_model or 'unknown'}"
    )
    positions = client.positions()
    print("Positions: " + (", ".join(f"{p.size:+f} {p.instrument}" for p in positions) or "none"))
    print(f"Open orders: {len(client.open_orders())}")
    if resting:
        return _resting(client, now)
    if roundtrip:
        if _run_active(settings):
            print("A paper run is active: the round trip would show as a mismatch. Not done.")
            return 2
        return _roundtrip(client, config_dir, now)
    return 0


def _run_active(settings: Settings) -> bool:
    if settings.database_url is None:
        return False
    with psycopg.connect(settings.database_url.get_secret_value()) as conn:
        exists = conn.execute("SELECT to_regclass('public.paper_runs') IS NOT NULL").fetchone()
        if not exists or not exists[0]:
            return False
        row = conn.execute("SELECT 1 FROM paper_runs WHERE status = 'running'").fetchone()
    return row is not None


def _resting(client: TestnetClient, now: int) -> int:
    calls = _two_sided(client.book_summary(), now)
    if not calls:
        print("No quoted BTC_USDC call 7 to 30 days away on testnet.")
        return 1
    name = str(calls[-1]["instrument_name"])  # far above the market: worth little
    price = client.instrument(name).tick_size
    state = client.resting_test_order(name, price, SIZE, label=f"p8-killtest-{now}")
    print(
        f"Left one buy order for {SIZE} BTC of {name} at {price} USDC on testnet ({state}). "
        f"Open orders now: {len(client.open_orders())}. Now run the kill switch."
    )
    return 0


def _roundtrip(client: TestnetClient, config_dir: Path, now: int) -> int:
    spread = pick_spread(client.book_summary(), now)
    if spread is None:
        print("No quoted call spread 7 to 30 days away on testnet; try again later.")
        return 1
    store = MemoryCopyStore()
    clock = _Clock(now)
    run_id = f"check{now}-roundtrip"  # labels carry the time, so they are never reused
    copier = Copier(client, store, run_id, clock, load_fees(config_dir))
    before = {p.instrument: p.size for p in client.positions()}
    print(f"Selling {SIZE} of {spread.short}, buying {spread.long} (testnet prices)")
    legs = {spread.short: -SIZE, spread.long: SIZE}
    copier.minute(CopyMinute(now, {"check": legs}, {"check": legs}, spread.quotes))
    rows = client.book_summary()
    quotes = {str(r["instrument_name"]): _quotes(r) for r in rows}
    clock.now += MS_PER_MINUTE
    print("Closing it again")
    flat = dict.fromkeys(legs, Decimal(0))
    for _ in range(3):
        copier.minute(CopyMinute(clock.now, {}, {"check": flat}, quotes))
        if not any(store.holdings(run_id).values()):
            break
    for o in store.orders.values():
        print(f"  order {o.purpose} {o.direction} {o.amount} {o.instrument} at {o.price}: "
              f"{o.status}, filled {o.filled} {o.detail}")  # fmt: skip
    for t in store.trades:
        when = f"{ms_to_datetime(t.ts_ms):%H:%M:%S}"
        print(f"  trade {when} {t.direction} {t.amount} {t.instrument} at {t.price}, fee {t.fee}")
    after = {p.instrument: p.size for p in client.positions()}
    flat_again = after == before
    print("Positions are back to where they were: PASS" if flat_again
          else f"Positions differ from before: {after}: CHECK")  # fmt: skip
    # The service's hourly check, on what testnet really answers (it must read our trades).
    checked = reconcile(
        client,
        trades=store.trades,
        orders=list(store.orders.values()),
        holdings={"before": before},
        since_ms=now - MS_PER_MINUTE,
        now_ms=clock.now + MS_PER_MINUTE,
    )
    print("Hourly-check rules on these trades: PASS" if checked.ok
          else f"Hourly-check rules: {'; '.join(checked.problems)}: CHECK")  # fmt: skip
    return 0 if flat_again and checked.ok and store.trades else 1


@dataclass
class _Clock:
    now: int

    def __call__(self) -> int:
        return self.now
