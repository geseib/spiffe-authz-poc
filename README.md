# SPIFFE/SPIRE + OIDC + token exchange + Cedar + Dogwood + CAEP: real-time entitlements POC

A working proof of concept of one identity fabric and one policy model for
people, workloads and AI agents, across clouds, with every step visible.

- **Workload identity (SPIFFE/SPIRE).** Two trust domains, `aws.poc.internal` and `gcp.poc.internal`, federated. Every service gets a 10-minute X.509-SVID, rotated automatically. No passwords or API keys anywhere.
- **People sign in (OIDC).** A small identity provider runs the authorization code flow with mandatory PKCE (S256), password plus an MFA push, and issues ID tokens and RFC 9068 access tokens. The web app verifies ID tokens (signature, audience, nonce, state).
- **Delegation (RFC 8693 token exchange).** For each task the agent trades the person's token plus its own JWT-SVID, over mTLS, for a 5-minute token that names the person (`sub`), the agent (`act`), the task (`authorization_details`) and is **bound to the agent's certificate** (RFC 8705 `cnf`).
- **Real-time facts (CAEP / SSF).** The IdP (sessions) and an HR feed (leavers) send events to a signals hub, which pushes **signed SETs** over mTLS to the token service and the gateway, with a heartbeat. Revocations take a priority lane. Each action has a **staleness budget**: facts older than it are withheld, so the request fails closed.
- **Relationships (SpiceDB).** A Zanzibar-style relationship store holds who owns each account and which AI agents each owner has authorized on it. The owner can withdraw an agent at any time from the web app; SpiceDB returns a **ZedToken** (Zanzibar's "zookie") for the change, which the web app saves on the account row. Every later check passes it back (`at_least_as_fresh`), so no check answers from data older than the withdrawal; payments and token issuance ask for `fully_consistent` data. A demo switch (`local/consistency.sh naive`) shows the stale answer you get without it.
- **Enforcement (tool gateway).** Seven gates per call: identity (mTLS) → token (signature, audience, expiry, `cnf` = this connection's certificate, `act` = caller) → task scope → facts and freshness → **relationships (SpiceDB)** → **Cedar** → **Dogwood** (history: approvals and hourly limits). Then Postgres, logged in with the gateway's own SVID and a narrow role.
- **Cross-cloud data.** Postgres in the "GCP" domain accepts only SPIRE-issued client certificates; its own server certificate rotates via spiffe-helper.
- **Visible.** Every component writes structured events. A **live console** (map, gates, fact freshness, timeline grouped by trace, scenario buttons), a **story-mode script** and a **colour-coded log viewer** show each step as it happens.

```mermaid
flowchart LR
  subgraph AWS["aws.poc.internal"]
    IDP[Identity provider<br/>OIDC + PKCE + MFA]
    W[Web app<br/>Cedar]
    STS[Token service<br/>RFC 8693]
    G[Tool gateway<br/>7 gates: SpiceDB + Cedar + Dogwood]
    Z[(SpiceDB<br/>relationships)]
    A[Payments agent]
    R[Research agent]
    S[Signals hub<br/>CAEP / SSF]
    HR[HR feed]
    SA[SPIRE]
  end
  subgraph GCP["gcp.poc.internal"]
    SG[SPIRE]
    P[(Postgres)]
  end
  Human((Person)) -- OIDC --> IDP --> W
  A -- token exchange, mTLS --> STS
  A -- bound token, mTLS --> G
  R -. replayed token: refused .-> G
  IDP -- session-revoked --> S
  HR -- leaver --> S
  S -- signed SETs + heartbeat --> STS & G
  G -- mTLS SVID --> P
  W -- mTLS SVID --> P
  W -- withdraw / restore agent, gets ZedToken --> Z
  G -- check, at least as fresh as ZedToken --> Z
  STS -- check, fully consistent --> Z
  SA <-. federation .-> SG
```

## Run it locally

Everything runs natively on one Linux host; each workload is a separate Unix
user, so the SPIRE `unix` workload attestor can tell them apart.

```bash
sudo local/install.sh     # SPIRE, spiffe-helper (sha256-pinned), builds dogwood-pdp, Python libs
sudo local/up.sh          # SPIRE x2 + federation, Postgres, SpiceDB, IdP, signals hub, token service, gateway, web app
sudo local/console.sh     # live console at http://127.0.0.1:8088
sudo local/e2e.sh         # 39 checks (~1 min); --rotation adds 4 more (~7 min)
sudo local/down.sh
```

Prerequisites: Linux x86_64, root, Python 3.11+, Rust stable, PostgreSQL 16+ server binaries.

## Showing it

| Tool | What you see |
| --- | --- |
| `sudo local/console.sh` → http://127.0.0.1:8088 | Architecture map that lights up per step, the gateway's seven gates turning green or red, fact age against each action's budget, the signals outbox, and a timeline grouped by trace. Buttons run every scenario below, or **Run the whole story**. Click a row for its details (claims, policies, fact ages). |
| `sudo local/demo.sh` | Story mode for a room, in six parts: people sign in; one payment end to end; a valid token is not a blank cheque; late facts; **Alice withdraws the agent (SpiceDB and ZedTokens)**; security revokes the session. Each part says what is about to happen, runs its steps (each followed by exactly the events it produced), then reviews the key steps, quoting the real log line behind each. `--auto` for no pauses, `--part 5` for one part. |
| `sudo local/logs.sh` | All components' events merged, one colour-coded line per step. `-v` adds details; `--trace <id> --once` shows one task. |
| http://127.0.0.1:8080 | The web app: sign in through the IdP (password `demo`), approve payments, see payments and the decision log. |
| http://127.0.0.1:8090/admin | IdP sessions, with a Revoke button (pushes CAEP session-revoked). |

Scenarios (console buttons, or the scripts directly):

```bash
sudo local/agent.sh login --user alice                     # Alice delegates to the agent (OIDC + PKCE + MFA)
sudo local/approve.sh dana ACC-100 "ACME Ltd" 60000        # Dana approves (web app, Cedar)
sudo local/agent.sh task --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
sudo local/agent.sh SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 61000 --reuse  # over the delegation
sudo local/steal.sh                                        # another workload replays the token: wrong certificate
sudo local/revoke.sh alice                                 # IdP revokes the session; next call denied before expiry
sudo local/hr.sh leaver bob | rehire bob                   # HR feed
sudo local/signals.sh pause | resume                       # lose the signals link; payments fail closed after 15 s
sudo local/delegation.sh withdraw alice ACC-100 payments-agent   # owner withdraws the agent (SpiceDB write + ZedToken)
sudo local/delegation.sh restore alice ACC-100 payments-agent
sudo local/consistency.sh naive | safe                     # demo: gateway checks without / with the ZedToken
```

## What the end-to-end test proves

`local/e2e.sh` runs 39 checks on a fresh stack, all passing; `--rotation` adds four more (43 total).

| Area | Checks |
| --- | --- |
| Identity | Web app holds an SVID; a process with no registration entry gets **no identity**; the gateway and the token service refuse TLS clients without an SVID |
| Cross-cloud DB | Web app logs into Postgres with its aws SVID, no password; the agent **cannot** log in even with a valid SVID; password and non-TLS logins are rejected |
| People | Web app sessions come from the IdP (password + MFA); the IdP refuses authorization requests **without PKCE** and code exchanges with the **wrong verifier**; Cedar blocks self-approval and cross-desk approval |
| Delegation | Calls with no usable token are refused; the agent reads Alice's account but **not Carol's** (Cedar); no approval → denied (Dogwood); approved payment goes through on one task token; **over the delegated amount** → Cedar denies; **another account** → task gate denies; a **copied token** replayed by another workload → bound to a different certificate; the research agent **can't get a payment token**; the 100,000/hour limit holds (Dogwood) |
| Relationships | Bob's agent reads ACC-200 while Bob authorizes it; after Bob withdraws it, the still-valid token is refused at once (`agent_authorization_withdrawn`) and the token service issues no new one; only the owner can change an account's agents; restore → works again; in naive mode the gateway asks SpiceDB for its fastest snapshot (and usually gets a stale allow right after the withdrawal), in safe mode the same request is refused at once |
| Real-time | Signals link down 17 s → payment denied (facts over the 15 s budget) while reads still work (120 s); link back → queued events drain and the payment goes through; IdP revocation → the still-valid token is refused at the gateway **and** the token service issues no new one; HR leaver → refused at both; rehire → works again |
| Evidence | Decision log, per-component event stream, and payments recording person, agent and task token id |
| Rotation | Web app and Postgres SVIDs rotate with no restart; the agent **re-exchanges** when its token is bound to the old certificate |

## Deploy to AWS + GCP

`terraform/` creates one EC2 instance (aws trust domain: SPIRE with `aws_iid`
node attestation, web app, gateway, agent) and one GCE VM (gcp trust domain:
SPIRE with `gcp_iit`, Postgres + spiffe-helper), with static IPs and firewall
rules that only open the bundle endpoint (8443) and Postgres (5432) to the
other side. SSH and the web app are open to `admin_cidr` only.

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars   # set project, your IP, SSH key, repo URL
terraform init && terraform apply
# wait ~10 min for boot, then link the trust domains once:
../deploy/federate.sh ubuntu@$(terraform output -raw aws_app_ip) ubuntu@$(terraform output -raw gcp_db_ip)
```

> **Status:** the local stack is tested end to end. The Terraform and `deploy/`
> scripts cover the original services (SPIRE, Postgres, web app, gateway,
> agent) and pass syntax checks, but have **not yet been applied in real
> accounts**, and don't yet start the IdP, token service or signals hub, so
> the gateway in the cloud build still needs those added. Expect to debug the first apply (most likely spots: the `aws_iid` and
> `gcp_iit` node-alias selectors and first-boot ordering).

## Layout

```
app/            idp.py, sts.py, signals.py, gateway.py, webapp.py, agent.py, hr.py, console.py(+html)
app/common/     SPIFFE TLS + JWT-SVIDs, mTLS server/client, JWT keys/JWKS, fact cache + SSF receiver,
                Cedar PDP, events, headless OIDC browser
app/tools/      logtail.py, decisions.py, webapp_login.py, callout.py (the demo's review lines)
policies/cedar/ schema, policies (@id-labelled), demo entity feed
policies/dogwood/ payments.dw (temporal rules), schema, trace.log (replayable)
policies/spicedb/ schema.zed (account owner, agent delegates), seed.json
docs/           aws-s3-rbac-abac-rebac.md: one role, one bucket, four access models
dogwood-pdp/    Rust JSON-lines wrapper around Dogwood's stateful Authorizer
local/          single-host stack: install, up, down, e2e, console, demo, logs, agent, approve,
                steal, revoke, hr, signals, up-spicedb, delegation, consistency
deploy/         cloud VM setup (systemd units), federation bootstrap
terraform/      AWS + GCP infrastructure
```

Replay the Dogwood rules without running anything else:

```bash
bin/dogwood replay policies/dogwood/payments.dw \
  --policy-schema policies/dogwood/schema.cedarschema --trace policies/dogwood/trace.log
```

(`bin/dogwood` is the Dogwood CLI; build it from [dogwood-policy/dogwood](https://github.com/dogwood-policy/dogwood) with `cargo build --release -p dogwood-cli`.)

## Known shortcuts (POC, not production)

| Shortcut | Production answer |
| --- | --- |
| Postgres maps the cert **CN** (first DNS SAN) to a role; it can't match the SPIFFE URI SAN natively | Postgres trusts only SPIRE CAs and DNS names are registration-controlled; for stronger binding, front the DB with an SVID-aware proxy (Envoy) or a `pg_ident` populated from SPIFFE IDs |
| Dogwood history lives in memory in `dogwood-pdp` and is lost on restart | Embed the Dogwood Local Engine (durable log + snapshots) or a replicated event store |
| Dogwood can't yet do arithmetic in comparisons, so the gateway passes `headroom = limit - amount` in context | Fine as-is (the gateway is the trusted enforcement point); remove once Dogwood supports it |
| Gateway bumps timestamps to keep them strictly increasing (seconds) | Use the engine's own clock and ordering guarantees |
| `SendPayment` is serialized per gateway process | Per-agent serialization in the engine, or count in-flight requests |
| The IdP is a small in-memory stand-in (demo password, simulated MFA push); user attributes come from `entities.json` | Corporate IdP (Okta, Entra ID) and HR/entitlement feeds pushed to each PDP cache |
| Token service, signals hub and fact caches are single in-memory processes | HA token service with keys in an HSM/KMS; durable event log (Kafka) with per-region caches and snapshots |
| Signing keys (IdP, token service, signals hub) are generated at start-up | Managed keys with rotation; verifiers already refetch JWKS on an unknown `kid` |
| Payment task tokens can be reused within their 5 minutes and delegated maximum | Track `jti` to make payment tokens single-use where the task is "one payment" |
| SETs are pushed to two fixed receivers | SSF stream management (subscriptions, verification) for every enforcement point |
| One SPIRE server per trust domain, SQLite datastore | HA SPIRE servers on Postgres/Aurora/Cloud SQL, nested SPIRE per region |
| SpiceDB runs with the in-memory datastore on loopback, callers authenticate with preshared keys, and the POC uses a 10 s quantization window so the stale window is easy to see | Postgres, CockroachDB or Spanner datastore, TLS or an mTLS sidecar in front (SpiceDB doesn't take SPIFFE client certificates), default 5 s quantization |
| The SpiceDB write and saving its ZedToken on the account are two steps, so for a few milliseconds a check can carry the previous token | Payments and token issuance already use `fully_consistent`; for stricter reads, write the token in the same transaction as the business change, or read through SpiceDB's Watch API |
| VMs with the `unix` workload attestor | EKS/GKE with `k8s_psat` node and `k8s` workload attestation |

## Natural next steps

1. Expose SPIRE's OIDC discovery endpoint and federate JWT-SVIDs into AWS IAM (`AssumeRoleWithWebIdentity`) and GCP Workload Identity Federation, so workloads get cloud credentials with no keys.
2. Put an OpenID AuthZEN API in front of the PDPs, so enforcement points don't care which engine decides.
3. Move desk membership and approval chains into SpiceDB too (ownership and agent delegation are there already), and use caveats for conditions such as payment limits.
4. Run Cedar Analysis in CI to diff what each policy change newly permits.
5. Wire the IdP, token service and signals hub into the cloud deploy, so the AWS + GCP build matches the local one.

## Learning material

- [`explainer/`](explainer/) — layered explainer page, presentation-mode slides, and an animated step-by-step workflow.
- [`dashboard/`](dashboard/) — weekly-ops KPI dashboard with sample data.
