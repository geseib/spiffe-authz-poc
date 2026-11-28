"""HR feed: reports joiners/leavers to the signals hub over mTLS.

  hr.py leaver alice     # alice has left: everyone should stop trusting her
  hr.py rehire alice
"""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.events import emit  # noqa: E402
from common.mtls import mtls_call  # noqa: E402
from common.spiffe_tls import SpiffeIdentity  # noqa: E402

TD = os.environ.get("TRUST_DOMAIN", "aws.poc.internal")
HUB = os.environ.get("SIGNALS_SPIFFE_ID", f"spiffe://{TD}/ns/iam/sa/signals")


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("leaver", "rehire"):
        print(__doc__)
        return 1
    status = "leaver" if sys.argv[1] == "leaver" else "active"
    user = sys.argv[2]
    trace = os.environ.get("TRACE") or secrets.token_hex(4)
    ident = SpiffeIdentity(os.environ["SPIFFE_AGENT_SOCKET"], os.environ.get("SVID_DIR") or tempfile.mkdtemp())
    emit("hr", "hr.change", f"HR system: {user} is now {status}", level="deny" if status == "leaver" else "ok",
         lane="time", trace=trace, user=user, status=status)
    code, resp = mtls_call(ident, int(os.environ.get("SIGNALS_PORT", "8446")), "POST", "/events", expect_id=HUB,
                           body={"type": "user-status", "subject": {"user": user}, "status": status},
                           headers={"X-Trace-Id": trace})
    print({"status": code, **resp})
    ident.source.close()
    return 0 if code == 202 else 1


if __name__ == "__main__":
    sys.exit(main())
