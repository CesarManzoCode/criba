#!/bin/sh
# Independent golden extraction (fixtures/README.md). Usage, from the repository root: golden.sh JOB_ID VARIANT
xz -dc "fixtures/go/$1.log.xz" \
| LC_ALL=C sed -E '1s/^\xEF\xBB\xBF//; s/^[^ ]+Z //; s/\x1B\[[0-9;?]*[A-Za-z]//g' \
| LC_ALL=C grep -E '^[[:space:]]*--- (PASS|FAIL|SKIP): [^ ]+( \([0-9]+\.[0-9]+s\))?$|^(ok|FAIL)[[:space:]]+github\.com/supabase/auth[^[:space:]]*[[:space:]]+[0-9.]+s$' \
| LC_ALL=C awk -v variant="$2" -v mod="github.com/supabase/auth" '
  BEGIN { n = 0 }
  $1 == "---" {
    result = tolower(substr($2, 1, length($2) - 1)); name = $3
    gsub(/[\\"]/, "\\\\&", name)
    ms = ($4 == "") ? "null" : int(substr($4, 2, length($4) - 3) * 1000 + 0.5)
    slash = index(name, "/")
    subtest = slash ? "\"" substr(name, slash + 1) "\"" : "null"
    head[n] = "{\"duration_ms\":" ms ",\"name\":\"" name "\",\"result\":\"" result "\",\"subtest\":" subtest ",\"unit\":\""
    tail[n++] = "\",\"variant\":\"" variant "\"}"
    next
  }
  {
    unit = ($2 == mod) ? "." : substr($2, length(mod) + 2)
    for (i = 0; i < n; i++) print head[i] unit tail[i]
    n = 0
  }' > "fixtures/go/$1.golden.jsonl"
