-- Demo banking schema. Least privilege per workload role.
CREATE ROLE bank_webapp LOGIN;
CREATE ROLE bank_gateway LOGIN;

\connect bank

CREATE TABLE accounts (
    id        text PRIMARY KEY,
    desk      text NOT NULL,
    owner     text NOT NULL,
    balance   numeric(14,2) NOT NULL,
    -- ZedToken from SpiceDB's last change to who may act on this account
    -- (Zanzibar calls it a zookie). Checks pass it back as at_least_as_fresh,
    -- so they never answer from relationship data older than that change.
    authz_token text
);

CREATE TABLE payments (
    id            bigserial PRIMARY KEY,
    from_account  text NOT NULL REFERENCES accounts(id),
    payee         text NOT NULL,
    amount        numeric(14,2) NOT NULL CHECK (amount > 0),
    requested_by  text NOT NULL,   -- SPIFFE ID of the agent
    on_behalf_of  text NOT NULL,   -- human the agent acts for
    approved_by   text,
    token_id      text,            -- jti of the task token that authorized it
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE approvals (
    id            bigserial PRIMARY KEY,
    from_account  text NOT NULL REFERENCES accounts(id),
    payee         text NOT NULL,
    amount        numeric(14,2) NOT NULL,
    approver      text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

INSERT INTO accounts (id, desk, owner, balance) VALUES
  ('ACC-100', 'fx',     'alice', 250000.00),
  ('ACC-200', 'fx',     'bob',    90000.00),
  ('ACC-300', 'rates',  'carol', 500000.00);

GRANT SELECT ON accounts, payments, approvals TO bank_webapp;
GRANT INSERT ON approvals TO bank_webapp;
GRANT USAGE ON SEQUENCE approvals_id_seq TO bank_webapp;
GRANT UPDATE (authz_token) ON accounts TO bank_webapp;   -- only this column

GRANT SELECT ON accounts, approvals TO bank_gateway;
GRANT SELECT, INSERT ON payments TO bank_gateway;
GRANT USAGE ON SEQUENCE payments_id_seq TO bank_gateway;
