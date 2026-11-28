"""Our testnet ledger against Deribit testnet, every hour (Phase 8).

- positions: per option, testnet's size against what our ledger says we hold; options past
  their expiry are left to settlement;
- trades: every trade on testnet since the run began (at most the last 23 hours, which testnet
  serves) must be one we recorded, and every one we recorded in that time must be on testnet;
- anything else on the account (a future, a combo position, a manual trade) is a mismatch.

A mismatch is reported, recorded and alerted; nothing is traded to "fix" it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from optlab.domain.clock import MS_PER_HOUR
from optlab.execution.copier import NETWORK_ERRORS, OrderRow, TradeRow, expiry_of
from optlab.execution.testnet import Account, TestnetClient, TestnetError, is_option

RECENT_MS = 23 * MS_PER_HOUR  # testnet serves the last 24 hours of trades
ZERO = Decimal(0)


@dataclass(frozen=True)
class Check:
    ts_ms: int
    ok: bool
    problems: list[str] = field(default_factory=list)
    expected: dict[str, Decimal] = field(default_factory=dict)  # our ledger
    positions: dict[str, Decimal] = field(default_factory=dict)  # testnet
    account: Account | None = None


def reconcile(
    client: TestnetClient,
    *,
    trades: Sequence[TradeRow],
    orders: Sequence[OrderRow],
    holdings: Mapping[str, Mapping[str, Decimal]],
    since_ms: int,
    now_ms: int,
) -> Check:
    since = max(since_ms, now_ms - RECENT_MS)
    expected: dict[str, Decimal] = {}
    for legs in holdings.values():
        for name, qty in legs.items():
            if expiry_of(name) > now_ms:
                expected[name] = expected.get(name, ZERO) + qty
    expected = {n: q for n, q in expected.items() if q}
    try:
        positions = client.positions()
        listed = client.trades_since(since, now_ms)
        account = client.account_summary()
    except (TestnetError, *NETWORK_ERRORS) as e:
        name = str(e) if isinstance(e, TestnetError) else type(e).__name__
        return Check(now_ms, False, [f"testnet could not be read: {name}"], expected)

    problems: list[str] = []
    actual: dict[str, Decimal] = {}
    for p in positions:
        if not is_option(p.instrument) or p.kind != "option":
            problems.append(f"{p.instrument}: a {p.kind} position of {p.size} we never made")
        elif expiry_of(p.instrument) > now_ms:
            actual[p.instrument] = p.size
    for name in sorted(set(expected) | set(actual)):
        ours, theirs = expected.get(name, ZERO), actual.get(name, ZERO)
        if ours != theirs:
            problems.append(f"{name}: testnet holds {theirs}, our ledger {ours}")

    labels = {o.label for o in orders}
    waiting = {o.label for o in orders if o.status == "sending"}
    recorded = {t.trade_id for t in trades if t.kind == "trade"}
    seen: set[str] = set()
    for t in listed:
        trade_id, label = str(t["trade_id"]), str(t.get("label") or "")
        seen.add(trade_id)
        if not is_option(str(t["instrument_name"])):
            if label not in labels:  # a combo trade of ours carries our label; its legs too
                problems.append(f"trade {trade_id} ({t['instrument_name']}) we never sent")
        elif trade_id not in recorded and label not in waiting:
            problems.append(f"trade {trade_id} ({t['instrument_name']}) not in our ledger")
    for row in trades:
        if row.kind == "trade" and since <= row.ts_ms <= now_ms and row.trade_id not in seen:
            problems.append(f"trade {row.trade_id} ({row.instrument}) not on testnet")

    return Check(now_ms, not problems, problems, expected, actual, account)
