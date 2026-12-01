#!/bin/bash
# Usage: bid_calc.sh <MSRP>
# Outputs max bid thresholds factoring in 20% buyer's premium for 70%, 60%, 50% off MSRP.

set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <MSRP>"
  exit 1
fi

MSRP=$1

python3 - "$MSRP" <<'EOF'
import sys

msrp = float(sys.argv[1])
premium = 1.20

print(f"MSRP: ${msrp:,.2f}")
print(f"Buyer's premium: 20%")
print()
print("Max bid to achieve target savings:")

for pct in [80, 70, 60, 50]:
    target_total = msrp * (1 - pct / 100)
    max_bid = target_total / premium
    effective_savings = (1 - (max_bid * premium) / msrp) * 100
    print(f"  {pct}% off  →  bid ≤ ${max_bid:,.2f}  (you pay ${max_bid * premium:,.2f} total)")
EOF
