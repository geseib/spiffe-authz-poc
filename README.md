# SPIFFE/SPIRE + Cedar + Dogwood: real-time entitlements POC

A working proof of concept for one identity fabric and one policy model
across clouds:

- **Workload identity (SPIFFE/SPIRE).** Two trust domains, `aws.poc.internal` and `gcp.poc.internal`, federated with each other. Every service gets a 10-minute X.509 SVID, rotated automatically. There are no passwords or API keys anywhere.
- **Cross-cloud database access.** A web app in the "AWS" domain logs into Postgres in the "GCP" domain using mutual TLS with SVIDs. Postgres trusts only SPIRE-issued certificates.
- **Human authorization (Cedar).** The web app checks every human action against Cedar policies: desk scoping, approver role, and separation of duties.
- **Agent authorization (Cedar + Dogwood).** An AI payments agent has no secrets and no database access. It calls a tool gateway with its SVID. The gateway checks Cedar (may this agent act on this account for this human?), then Dogwood (is this allowed given what the agent already did?), and logs every decision.

```mermaid
flowchart LR
  subgraph AWS["aws.poc.internal"]
    SA[SPIRE server + agent]
    W[Web app<br/>Cedar]
    G[Tool gateway<br/>Cedar + Dogwood]
    A[Payments agent]
  end
  subgraph GCP["gcp.poc.internal"]
    SG[SPIRE server + agent]
    H[spiffe-helper]
    P[(Postgres)]
  end
  SA <-. federation: bundle exchange .-> SG
  A -- mTLS SVID --> G
  W -- mTLS SVID --> P
  G -- mTLS SVID --> P
  H -- rotates TLS certs --> P
  Human((Human)) -- demo sign-in --> W
```

## What the end-to-end test proves

`local/e2e.sh` runs 20 checks against a fresh stack, all passing; `--rotation` adds four more (24 total), including Postgres hot-reloading its rotated certificate:

| Area | Check |
| --- | --- |
| Identity | Web app holds an SVID; a process with no registration entry gets **no identity**; the gateway refuses TLS clients without an SVID |
| Cross-cloud DB | Web app logs into Postgres with its aws SVID, no password; the agent **cannot** log in even with a valid SVID; password and non-TLS logins are rejected |
| Cedar (humans) | Users only see their desk's accounts; an approver can't approve from an account they own; a rates approver can't approve an fx payment |
| Cedar (agents) | The agent acting for alice can't touch carol's account |
| Dogwood (agents) | A payment with no approval is denied. Once approved, it goes through. A different amount than approved is denied. A second approved payment that breaks the 100,000/hour limit is denied |
| Rotation | Web app and Postgres SVIDs rotate with no restart (spiffe-helper SIGHUPs Postgres); database and gateway calls keep working |

## Run it locally

Everything runs natively on one Linux host; each workload is a separate Unix
user, so the SPIRE `unix` workload attestor can tell them apart.

```bash
sudo local/install.sh     # SPIRE, spiffe-helper (sha256-pinned), builds dogwood-pdp, Python libs
sudo local/up.sh          # SPIRE x2 + federation, Postgres, gateway, web app
sudo local/e2e.sh         # 20 checks
open http://127.0.0.1:8080   # switch users with the demo sign-in links

# Drive the agent yourself
sudo local/agent.sh GetBalance  --for alice --account ACC-100
sudo local/agent.sh SendPayment --for alice --account ACC-100 --payee "ACME Ltd" --amount 60000
sudo local/down.sh
```

Prerequisites: Linux x86_64, root, Python 3.11+, Rust stable, PostgreSQL 16+ server binaries.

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
> scripts are written to match it and pass syntax checks, but have **not yet
> been applied in real accounts**. Expect to debug the first apply (most likely spots: the `aws_iid` and
> `gcp_iit` node-alias selectors and first-boot ordering).

## Layout

```
app/            webapp.py, gateway.py, agent.py, common/ (SPIFFE TLS, Cedar PDP)
policies/cedar/ schema, policies (@id-labelled), demo entity feed
policies/dogwood/ payments.dw (temporal rules), schema, trace.log (replayable)
docs/           aws-s3-rbac-abac-rebac.md: one role, one bucket, four access models
dogwood-pdp/    Rust JSON-lines wrapper around Dogwood's stateful Authorizer
local/          single-host stack: install, up, down, e2e, agent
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
| Human sign-in is a demo picker; users come from `entities.json` | Corporate IdP (OIDC) and HR/entitlement feeds pushed to each PDP cache |
| Agent delegation is a plain `onBehalfOf` field | RFC 8693 token exchange: the agent's SVID + the user's token produce a short-lived delegated token |
| One SPIRE server per trust domain, SQLite datastore | HA SPIRE servers on Postgres/Aurora/Cloud SQL, nested SPIRE per region |
| VMs with the `unix` workload attestor | EKS/GKE with `k8s_psat` node and `k8s` workload attestation |

## Natural next steps

1. Expose SPIRE's OIDC discovery endpoint and federate JWT-SVIDs into AWS IAM (`AssumeRoleWithWebIdentity`) and GCP Workload Identity Federation, so workloads get cloud credentials with no keys.
2. Put an OpenID AuthZEN API in front of the PDPs, so enforcement points don't care which engine decides.
3. Add a relationship store (SpiceDB or OpenFGA) for desk, ownership and delegation facts, and feed results to Cedar as context.
4. Run Cedar Analysis in CI to diff what each policy change newly permits.
5. Subscribe the PDPs to CAEP/SSF events for real-time revocation.

## Learning material

- [`explainer/`](explainer/) — layered explainer page, presentation-mode slides, and an animated step-by-step workflow.
- [`dashboard/`](dashboard/) — weekly-ops KPI dashboard with sample data.
