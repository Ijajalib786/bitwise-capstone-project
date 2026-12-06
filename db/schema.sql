-- Synthetic sandbox schema. Loaded by reset.sql, which creates schema "ops" first.
-- No card numbers, bank account numbers or routing numbers anywhere.

-- Marker the sandbox runner looks for before it runs anything, so a connection that was
-- pointed at some other database is refused. Keep it in step with SANDBOX_MARKER in
-- backend/app/db/sandbox.py.
COMMENT ON SCHEMA ops IS 'scriptsmith synthetic sandbox';

CREATE TABLE ops.merchants (
    merchant_id  text PRIMARY KEY CHECK (merchant_id ~ '^MRC-[0-9]{6}$'),
    name         text NOT NULL UNIQUE,
    status       text NOT NULL CHECK (status IN ('ACTIVE', 'SUSPENDED', 'CLOSED')),
    created_date date NOT NULL
);

CREATE TABLE ops.transactions (
    transaction_id   text PRIMARY KEY CHECK (transaction_id ~ '^TXN-[0-9]{8}$'),
    merchant_id      text NOT NULL REFERENCES ops.merchants,
    amount           numeric(12, 2) NOT NULL CHECK (amount > 0),
    currency         text NOT NULL CHECK (currency = 'USD'),
    transaction_date date NOT NULL,
    -- Target for the composite foreign keys below
    UNIQUE (transaction_id, merchant_id)
);

CREATE TABLE ops.chargebacks (
    case_id        text PRIMARY KEY CHECK (case_id ~ '^CB-[0-9]{6}$'),
    transaction_id text NOT NULL,
    merchant_id    text NOT NULL,
    amount         numeric(12, 2) NOT NULL CHECK (amount > 0),
    currency       text NOT NULL CHECK (currency = 'USD'),
    reason_code    text NOT NULL CHECK (reason_code IN
                       ('FRAUD', 'NOT_RECEIVED', 'NOT_AS_DESCRIBED', 'CREDIT_NOT_PROCESSED')),
    status         text NOT NULL CHECK (status IN ('OPEN', 'REPRESENTMENT', 'WON', 'LOST')),
    status_reason  text CHECK (status_reason IN
                       ('WON_ON_REPRESENTMENT', 'ISSUER_REVERSAL', 'DATA_CORRECTION')),
    received_date  date NOT NULL,
    updated_at     timestamptz NOT NULL,
    -- A case can't point at another merchant's transaction
    FOREIGN KEY (transaction_id, merchant_id)
        REFERENCES ops.transactions (transaction_id, merchant_id)
);

CREATE TABLE ops.disputes (
    dispute_id     text PRIMARY KEY CHECK (dispute_id ~ '^DSP-[0-9]{6}$'),
    transaction_id text NOT NULL,
    merchant_id    text NOT NULL,
    dispute_amount numeric(12, 2) NOT NULL CHECK (dispute_amount > 0),
    currency       text NOT NULL CHECK (currency = 'USD'),
    status         text NOT NULL CHECK (status IN ('OPEN', 'UNDER_REVIEW', 'RESOLVED', 'CLOSED')),
    duplicate_of   text REFERENCES ops.disputes CHECK (duplicate_of <> dispute_id),
    closure_reason text CHECK (closure_reason IN
                       ('DUPLICATE', 'RESOLVED_WITH_CUSTOMER', 'WITHDRAWN')),
    opened_date    date NOT NULL,
    updated_at     timestamptz NOT NULL,
    FOREIGN KEY (transaction_id, merchant_id)
        REFERENCES ops.transactions (transaction_id, merchant_id)
);

CREATE TABLE ops.reserves (
    reserve_id     text PRIMARY KEY CHECK (reserve_id ~ '^RSV-[0-9]{6}$'),
    merchant_id    text NOT NULL REFERENCES ops.merchants,
    reserve_amount numeric(12, 2) NOT NULL CHECK (reserve_amount >= 0),
    currency       text NOT NULL CHECK (currency = 'USD'),
    status         text NOT NULL CHECK (status IN ('HELD', 'RELEASED')),
    held_date      date NOT NULL,
    release_date   date,
    updated_at     timestamptz NOT NULL,
    CHECK ((status = 'RELEASED') = (release_date IS NOT NULL))
);

CREATE TABLE ops.ach_returns (
    return_id       text PRIMARY KEY CHECK (return_id ~ '^ACH-[0-9]{6}$'),
    transaction_id  text NOT NULL,
    merchant_id     text NOT NULL,
    return_code     text NOT NULL CHECK (return_code ~ '^R[0-9]{2}$'),
    return_category text NOT NULL CHECK (return_category IN
                        ('INSUFFICIENT_FUNDS', 'ACCOUNT_CLOSED', 'INVALID_ACCOUNT',
                         'UNAUTHORIZED', 'ADMINISTRATIVE')),
    amount          numeric(12, 2) NOT NULL CHECK (amount > 0),
    currency        text NOT NULL CHECK (currency = 'USD'),
    return_date     date NOT NULL,
    updated_at      timestamptz NOT NULL,
    FOREIGN KEY (transaction_id, merchant_id)
        REFERENCES ops.transactions (transaction_id, merchant_id)
);
