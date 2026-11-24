"""Embedded Cedar decision point.

Policies and schema are loaded from the policy repo; principal entities come
from the (demo) entity feed; resource entities are built from live Postgres
rows. Every decision is returned with the ids of the policies that decided it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import cedarpy

ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = ROOT / "policies" / "cedar"


class CedarPdp:
    def __init__(self, policy_dir: Path = POLICY_DIR):
        self.policies = (policy_dir / "policies.cedar").read_text()
        self.schema = (policy_dir / "schema.cedarschema").read_text()
        # cedarpy names policies policy0..N in file order; map back to @id labels.
        self.ids = re.findall(r'@id\("([^"]+)"\)', self.policies)
        self.directory = json.loads((policy_dir / "entities.json").read_text())
        result = cedarpy.validate_policies(self.policies, self.schema)
        if not result.validation_passed:
            raise RuntimeError(f"Cedar policies failed validation: {result.errors}")

    # -- entities --------------------------------------------------------------
    def user_entities(self) -> list[dict]:
        out = []
        for name, u in self.directory["users"].items():
            out.append({
                "uid": {"type": "Bank::User", "id": name},
                "attrs": {"name": name, "role": u["role"], "desk": u["desk"]},
                "parents": [{"type": "Bank::Desk", "id": u["desk"]}],
            })
        return out

    def agent_entities(self) -> list[dict]:
        out = []
        for sid, a in self.directory["agents"].items():
            out.append({
                "uid": {"type": "Bank::Agent", "id": sid},
                "attrs": {"spiffeId": sid},
                "parents": [{"type": "Bank::AgentGroup", "id": g} for g in a["groups"]],
            })
        return out

    @staticmethod
    def account_entity(row: dict) -> dict:
        return {
            "uid": {"type": "Bank::Account", "id": row["id"]},
            "attrs": {"desk": row["desk"], "owner": row["owner"]},
            "parents": [],
        }

    def _label(self, name: str) -> str:
        m = re.fullmatch(r"policy(\d+)", name)
        if m and int(m.group(1)) < len(self.ids):
            return self.ids[int(m.group(1))]
        return name

    # -- decisions -------------------------------------------------------------
    def decide(self, principal: tuple[str, str], action: str, account: dict,
               context: dict | None = None) -> tuple[bool, list[str]]:
        entities = self.user_entities() + self.agent_entities() + [self.account_entity(account)]
        request = {
            "principal": f'{principal[0]}::"{principal[1]}"',
            "action": f'Bank::Action::"{action}"',
            "resource": f'Bank::Account::"{account["id"]}"',
            "context": context or {},
        }
        result = cedarpy.is_authorized(request, self.policies, entities, schema=self.schema)
        reasons = [self._label(r) for r in (result.diagnostics.reasons if result.diagnostics else [])]
        errors = list(result.diagnostics.errors) if result.diagnostics else []
        if errors:
            return False, [f"error: {e}" for e in errors]
        return result.allowed, reasons
