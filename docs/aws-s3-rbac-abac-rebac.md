# One role, one bucket, four ways to grant access

The same request throughout: the **`fx-analyst`** role wants to read objects in
the bucket **`bank-fx-trades`** (account `111122223333`).

| # | Where the rule lives | Common name | Model | Decides on |
| --- | --- | --- | --- | --- |
| 1 | Policy attached to the **role** | Identity-based policy | RBAC | "This role may read this bucket" |
| 2 | Policy attached to the **bucket** | Resource-based policy (bucket policy) | RBAC | "This bucket lets this role read it" |
| 3 | Either place, **comparing tags** | Tag-based policy | ABAC | "Role's desk tag = bucket's desk tag" |
| 4 | Outside IAM: **relationship graph** + broker | Relationship-based / Zanzibar-style | ReBAC | "Alice is on a team that belongs to the desk that owns this dataset" |

Models 1 and 2 are both RBAC: the permission is keyed to the role's identity.
They differ only in **which side holds the rule**: principal-centric or resource-centric.

---

## 1. RBAC, identity-based: the policy is on the role

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListTheBucket",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::bank-fx-trades"
    },
    {
      "Sid": "ReadObjects",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::bank-fx-trades/*"
    }
  ]
}
```

- Attached to `arn:aws:iam::111122223333:role/fx-analyst`. No `Principal` element: the principal is whoever holds the policy.
- Answers "what can this role do?" Easy to review per job function.
- Scales badly: every new bucket means editing every role that needs it, and IAM managed policies are capped at 6,144 characters.

## 2. RBAC, resource-based: the policy is on the bucket

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "FxAnalystRead",
      "Effect": "Allow",
      "Principal": { "AWS": "arn:aws:iam::111122223333:role/fx-analyst" },
      "Action": ["s3:ListBucket", "s3:GetObject"],
      "Resource": [
        "arn:aws:s3:::bank-fx-trades",
        "arn:aws:s3:::bank-fx-trades/*"
      ]
    }
  ]
}
```

- Attached to the bucket. It **must** name a `Principal`.
- Answers "who can touch this data?", which is the data owner's view and what auditors ask.
- Capped at 20 KB per bucket policy, which limits how many roles one bucket can list.

**How 1 and 2 combine (S3 evaluation):**

| Situation | Access granted when |
| --- | --- |
| Role and bucket in the **same account** | Either the role policy **or** the bucket policy allows it (union) |
| Role and bucket in **different accounts** | **Both** allow it: the role's account and the bucket's account must each consent |
| Any explicit `Deny` anywhere (role, bucket, SCP, RCP, permissions boundary, session policy) | Never: explicit deny always wins |

## 3. ABAC: compare tags instead of naming things

Tag the **role** (or pass session tags from the IdP for humans):
`desk = fx`, `clearance = confidential`.

Tag the **bucket**: `desk = fx`, `classification = confidential`.
For S3 general purpose buckets, ABAC must be **switched on per bucket** (bucket
Properties, or the API). Access points and directory buckets have it on by default.

**3a. On the role** (one policy reused by every desk's role):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadBucketsOfMyDesk",
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetObject"],
      "Resource": ["arn:aws:s3:::*", "arn:aws:s3:::*/*"],
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/desk": "${aws:PrincipalTag/desk}"
        }
      }
    }
  ]
}
```

**3b. On the bucket** (the data owner sets the rule once; any matching principal gets in):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SameDeskOnly",
      "Effect": "Allow",
      "Principal": { "AWS": "arn:aws:iam::111122223333:root" },
      "Action": ["s3:ListBucket", "s3:GetObject"],
      "Resource": ["arn:aws:s3:::bank-fx-trades", "arn:aws:s3:::bank-fx-trades/*"],
      "Condition": {
        "StringEquals": { "aws:PrincipalTag/desk": "fx" }
      }
    },
    {
      "Sid": "ConfidentialNeedsClearance",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::bank-fx-trades/*",
      "Condition": {
        "StringNotEquals": { "aws:PrincipalTag/clearance": "confidential" }
      }
    }
  ]
}
```

Here `"AWS": "...:root"` means "principals of this account". It does not mean the root user.

- New desk, new bucket, new hire: **no policy edits**, only tags. That is the scaling win.
- **The tags become the security boundary.** Lock down who can set them: an SCP that denies `iam:TagRole`, `s3:PutBucketTagging` and session-tag changes on `desk`/`clearance` except from the provisioning pipeline, and require tags at creation with `aws:RequestTag` and `aws:TagKeys`.
- Object-level ABAC can also use **object tags** (`s3:ExistingObjectTag/classification`). Test object actions against bucket tags in your account before relying on them.

## 4. ReBAC: decide on relationships, then enforce through IAM

IAM evaluates one principal against one resource. It **cannot follow a chain** like:

```
alice  --member-->  team:fx-options  --part_of-->  desk:fx  --owns-->  dataset:fx-trades  --stored_in-->  s3://bank-fx-trades/options/
dana   --delegated_viewer (approved, expires Friday)-->  dataset:fx-trades
```

Two ways to get there on AWS:

**4a. S3 Access Grants: a one-hop "relationship" built into S3.** You register a
location (bucket or prefix, mapped to an IAM role), then grant READ, WRITE or
READWRITE on a prefix to an IAM principal **or a directory user/group** from
IAM Identity Center. Callers get temporary credentials scoped to that prefix,
and CloudTrail records the end user. That covers "group X can read prefix Y" well. It does not cover deeper graphs
(team → desk → owns → dataset) or conditional relationships.

**4b. A real relationship engine plus a credential broker.** The decision is made
outside IAM; IAM only enforces the result.

```
caller (alice via IdP, or an agent via SPIFFE SVID)
   |  "read s3://bank-fx-trades/options/2026-11.parquet"
   v
data-access broker (PEP)
   |-- SpiceDB / OpenFGA: CheckPermission(dataset:fx-trades, read, user:alice)?   (graph)
   |-- Cedar: any forbid? (classification vs clearance, time, SoD)               (rules)
   v  allow
STS AssumeRole(broker-target-role) with an inline SESSION POLICY
   scoped to arn:aws:s3:::bank-fx-trades/options/*, 15-minute duration
   (or an S3 presigned URL)
```

SpiceDB schema for the graph:

```zed
definition user {}
definition team   { relation member: user }
definition desk {
  relation team: team
  permission member = team->member            // one hop per arrow
}
definition dataset {
  relation owner_desk: desk
  relation delegated_viewer: user with not_expired
  permission read = owner_desk->member + delegated_viewer
}
caveat not_expired(now timestamp, expires timestamp) { now < expires }
```

The session policy the broker passes to STS (the effective permission is the
**intersection** of the target role's policy and this one):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "s3:GetObject",
    "Resource": "arn:aws:s3:::bank-fx-trades/options/*"
  }]
}
```

- Relationships change in seconds (someone moves team; a delegation expires), and the next credential reflects it. No IAM policy or tag changes.
- You can ask the reverse question: "who can read `dataset:fx-trades`?" That's the evidence an access review needs.
- Cost: the broker is now tier-0, and it must be the only path to the data. The bucket policy should deny everyone except the broker's target role.

## Same request, four answers

| | Rule says | Change needed when Alice joins fx-options |
| --- | --- | --- |
| RBAC (role policy) | `fx-analyst` may read `bank-fx-trades` | Assign Alice the `fx-analyst` role |
| RBAC (bucket policy) | Bucket trusts `fx-analyst` | Same; the bucket policy is untouched |
| ABAC | Principal `desk` tag = bucket `desk` tag | IdP sends `desk=fx` as a session tag |
| ReBAC | `read = owner_desk->member` (desk member = its teams' members) | Write one tuple: `team:fx-options#member@user:alice` |

**Rule of thumb for a large estate:** IAM RBAC and SCPs/RCPs are the coarse guardrails.
ABAC covers the broad "same desk / same classification" cases at scale. A
relationship engine plus a broker handles fine-grained, fast-changing,
ownership-and-delegation cases. Cedar sits alongside for rules that need
`forbid`, separation of duties, and formal analysis.
