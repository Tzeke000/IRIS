#!/usr/bin/env bash
# retools_update_check.sh — are newer REA (rea-agents) / ReversePort releases on npm than the ones installed in ~/opt/retools? (Zeke 11-14: "if updates come, alert me")
# Read-only: prints installed vs latest; exit 0 = up to date, 10 = an update exists (tell Zeke on Discord — DON'T auto-install: new versions get the same security review first).
export PATH=/home/iris/opt/node22/bin:$PATH
rc=0
for pair in "rea-agents:/home/iris/opt/retools/rea/node_modules/rea-agents" "reverseport:/home/iris/opt/retools/reverseport/node_modules/reverseport"; do
  name=${pair%%:*}; dir=${pair#*:}
  have=$(node -p "require('$dir/package.json').version" 2>/dev/null || echo "?")
  latest=$(timeout 30 npm view "$name" version 2>/dev/null || echo "?")
  if [ "$latest" != "?" ] && [ "$have" != "$latest" ]; then echo "⬆ $name: installed $have → npm latest $latest (UPDATE AVAILABLE — tell Zeke)"; rc=10; else echo "✓ $name: $have (latest $latest)"; fi
done
exit $rc
