"""The paper service's ledgers (Phase 8).

Two ledgers (Damian, 28 Nov 2026):

- the paper ledger, ``paper_*``: v1 run forward on the live recording, every fill at the
  production bid/ask of its minute, the same records a backtest makes, plus a hash per minute
  that a replay must reproduce;
- the testnet ledger, ``testnet_*``: the copy of each paper fill sent to Deribit testnet, what
  testnet filled, and the hourly checks against testnet's positions.

``paper_controls`` holds Damian's kill and resume commands; risk events of the paper service
join backtests' in ``risk_events``, now with the paper run's id.

No foreign keys: the nightly export copies each table on its own and a restore loads them in any
order. Plain PostgreSQL tables, no hypertables.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


UPGRADE = r"""
CREATE TABLE paper_runs (
    run_id        text PRIMARY KEY,
    name          text NOT NULL,
    config        jsonb NOT NULL,
    config_hash   text NOT NULL,
    settings      jsonb NOT NULL,
    settings_hash text NOT NULL,
    git_commit    text NOT NULL,
    start_ms      bigint NOT NULL,
    created_ms    bigint NOT NULL,
    ended_ms      bigint,
    status        text NOT NULL CHECK (status IN ('running', 'diverged', 'ended')),
    note          text NOT NULL
);
-- At most one run that has not ended.
CREATE UNIQUE INDEX paper_runs_current_idx ON paper_runs ((true)) WHERE status <> 'ended';

CREATE TABLE paper_minutes (
    run_id       text NOT NULL,
    ts_ms        bigint NOT NULL,
    flagged      boolean NOT NULL,
    flags        text NOT NULL,
    record_hash  text NOT NULL,
    processed_ms bigint NOT NULL,
    live         boolean NOT NULL,
    PRIMARY KEY (run_id, ts_ms)
);

-- The signals each minute was decided on, so a restart catches up without recomputing them.
CREATE TABLE paper_signals (
    run_id  text NOT NULL,
    ts_ms   bigint NOT NULL,
    signals jsonb NOT NULL,
    PRIMARY KEY (run_id, ts_ms)
);

CREATE TABLE paper_orders (
    run_id     text NOT NULL,
    ticket_id  text NOT NULL,
    leg        integer NOT NULL,
    group_id   text,
    ts_ms      bigint NOT NULL,
    instrument text NOT NULL,
    direction  text NOT NULL CHECK (direction IN ('buy', 'sell')),
    intent     text NOT NULL CHECK (intent IN ('open', 'close')),
    requested  numeric NOT NULL,
    filled     numeric NOT NULL,
    status     text NOT NULL CHECK (status IN ('filled', 'partial', 'unfilled', 'rejected')),
    reason     text NOT NULL,
    detail     text NOT NULL,
    PRIMARY KEY (run_id, ticket_id, leg)
);

CREATE TABLE paper_fills (
    run_id         text NOT NULL,
    fill_id        integer NOT NULL,
    ticket_id      text,
    group_id       text,
    ts_ms          bigint NOT NULL,
    instrument     text NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('trade', 'settlement')),
    direction      text NOT NULL CHECK (direction IN ('buy', 'sell')),
    amount         numeric NOT NULL,
    price          numeric NOT NULL,
    fee            numeric NOT NULL,
    index_price    numeric,
    mid            numeric,
    mark           numeric,
    delivery_price numeric,
    PRIMARY KEY (run_id, fill_id)
);

CREATE TABLE paper_positions (
    run_id      text NOT NULL,
    seq         integer NOT NULL,
    ts_ms       bigint NOT NULL,
    group_id    text NOT NULL,
    instrument  text NOT NULL,
    qty         numeric NOT NULL,
    entry_value numeric NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE paper_equity (
    run_id             text NOT NULL,
    ts_ms              bigint NOT NULL,
    equity             numeric NOT NULL,
    liquidation_equity numeric NOT NULL,
    cash               numeric NOT NULL,
    option_value       numeric NOT NULL,
    hedge_unrealised   numeric NOT NULL,
    option_pnl         numeric NOT NULL,
    hedge_pnl          numeric NOT NULL,
    fees               numeric NOT NULL,
    funding            numeric NOT NULL,
    open_groups        integer NOT NULL,
    max_loss           numeric,
    initial_margin     numeric NOT NULL,
    maintenance_margin numeric NOT NULL,
    delta              numeric NOT NULL,
    vega               numeric NOT NULL,
    stale_marks        integer NOT NULL,
    PRIMARY KEY (run_id, ts_ms)
);

CREATE TABLE paper_holdings (
    run_id     text NOT NULL,
    ts_ms      bigint NOT NULL,
    instrument text NOT NULL,
    qty        numeric NOT NULL,
    mark       numeric NOT NULL,
    stale      boolean NOT NULL,
    forward    numeric,
    iv         double precision,
    bid        numeric,
    ask        numeric,
    PRIMARY KEY (run_id, ts_ms, instrument)
);

CREATE TABLE paper_groups (
    run_id      text NOT NULL,
    group_id    text NOT NULL,
    opened_ms   bigint NOT NULL,
    closed_ms   bigint,
    thesis      text NOT NULL,
    reason      text NOT NULL,
    exit_reason text NOT NULL,
    realised    numeric NOT NULL,
    fees        numeric NOT NULL,
    PRIMARY KEY (run_id, group_id)
);

-- Damian's kill and resume commands; applied_ms is the minute the service acted on each.
CREATE TABLE paper_controls (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action       text NOT NULL CHECK (action IN ('kill', 'resume')),
    reason       text NOT NULL,
    requested_ms bigint NOT NULL,
    run_id       text,
    applied_ms   bigint
);

-- The paper service's heartbeat, for the status command.
CREATE TABLE paper_status (
    run_id         text PRIMARY KEY,
    updated_ms     bigint NOT NULL,
    last_minute_ms bigint,
    note           text NOT NULL
);

CREATE TABLE testnet_orders (
    label       text PRIMARY KEY,
    run_id      text NOT NULL,
    group_id    text NOT NULL,
    ts_ms       bigint NOT NULL,
    sent_ms     bigint NOT NULL,
    purpose     text NOT NULL CHECK (purpose IN ('entry', 'exit', 'unwind')),
    instrument  text NOT NULL,
    direction   text NOT NULL CHECK (direction IN ('buy', 'sell')),
    amount      numeric NOT NULL,
    price       numeric NOT NULL,
    reduce_only boolean NOT NULL,
    status      text NOT NULL CHECK (status IN
                    ('sending', 'filled', 'partial', 'unfilled', 'rejected', 'not sent',
                     'unknown')),
    filled      numeric NOT NULL,
    order_id    text,
    detail      text NOT NULL
);
CREATE INDEX testnet_orders_run_idx ON testnet_orders (run_id, status);

CREATE TABLE testnet_trades (
    trade_id   text PRIMARY KEY,
    run_id     text NOT NULL,
    label      text,
    group_id   text NOT NULL,
    ts_ms      bigint NOT NULL,
    instrument text NOT NULL,
    direction  text NOT NULL CHECK (direction IN ('buy', 'sell')),
    amount     numeric NOT NULL,
    price      numeric NOT NULL,
    fee        numeric NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('trade', 'settlement'))
);
CREATE INDEX testnet_trades_run_idx ON testnet_trades (run_id, ts_ms);

CREATE TABLE testnet_checks (
    run_id               text NOT NULL,
    ts_ms                bigint NOT NULL,
    ok                   boolean NOT NULL,
    problems             jsonb NOT NULL,
    expected             jsonb NOT NULL,
    positions            jsonb NOT NULL,
    equity               numeric,
    initial_margin       numeric,
    maintenance_margin   numeric,
    paper_equity         numeric,
    paper_initial_margin numeric,
    PRIMARY KEY (run_id, ts_ms)
);

-- Paper risk events now name their run too.
ALTER TABLE risk_events DROP CONSTRAINT risk_events_check;
ALTER TABLE risk_events ADD CONSTRAINT risk_events_check
    CHECK (source = 'paper' OR run_id IS NOT NULL);
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    # Dropping these would delete both ledgers and the commands log. Not automated: CLAUDE.md
    # needs Damian's explicit yes and a verified backup first.
    raise NotImplementedError("0006 has no automatic downgrade")
