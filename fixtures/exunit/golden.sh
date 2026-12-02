#!/bin/sh
# Independent golden extraction (fixtures/README.md). Usage, from the repository root: golden.sh JOB_ID VARIANT PARTITION
xz -dc "fixtures/exunit/$1.log.xz" \
| LC_ALL=C sed -E '1s/^\xEF\xBB\xBF//; s/\r$//; s/^[^ ]+Z //; s/\x1B\[[0-9;?]*[A-Za-z]//g' \
| LC_ALL=C awk -v variant="$2" -v partition="$3" '
  function esc(s) { gsub(/[\\"]/, "\\\\&", s); return s }
  function rec(i, result, attempt, inferred) {
    sub_ = (subtest[i] == "") ? "null" : "\"" esc(subtest[i]) "\""
    return "{\"inferred\":" inferred ",\"name\":\"" esc(name[i]) "\",\"partition\":" partition \
      ",\"result\":\"" result "\",\"retry_attempt\":" attempt ",\"subtest\":" sub_ \
      ",\"unit\":\"" esc(unit[i]) "\",\"variant\":\"" variant "\"}"
  }
  BEGIN { att = 1; n = 0; open = 0 }
  att == 1 && /retrying only the failed tests/ { att = 2; open = 0; next }
  att == 2 && (/There are no tests to run/ || /Retry selected no tests/) { inconclusive = 1; open = 0; next }
  /^ +[0-9]+\) (doc)?test .* \([A-Za-z0-9_.]+\)$/ {
    line = $0; sub(/^ +[0-9]+\) /, "", line)
    module = line; sub(/.* \(/, "", module); sub(/\)$/, "", module)
    title = substr(line, 1, length(line) - length(module) - 3)
    n++; name[n] = module " " title; subtest[n] = ""; unit[n] = "?"; attempt[n] = att
    open = 1; hdr = NR; want_unit = 1; next
  }
  /^ +[0-9]+\) [A-Z][A-Za-z0-9_.]*: failure on setup_all callback/ {
    module = $2; sub(/:$/, "", module)
    n++; name[n] = module " setup_all"; subtest[n] = ""; unit[n] = "?"; attempt[n] = att
    open = 1; hdr = NR; want_unit = 0; next
  }
  /^Finished in / { open = 0; next }
  /^([0-9]+ doctests?, )?[0-9]+ tests?, [0-9]+ failures?/ { open = 0; if (att == 2) done2 = 1; next }
  open && NR == hdr + 1 && /^ +Parameters: / { p = $0; sub(/^ +Parameters: /, "", p); subtest[n] = p; next }
  open && want_unit && /^ +test\/[^ ]+\.exs:[0-9]+$/ { u = $0; sub(/^ +/, "", u); sub(/:[0-9]+$/, "", u); unit[n] = u; want_unit = 0 }
  END {
    for (i = 1; i <= n; i++) if (attempt[i] == 1) print rec(i, "fail", 1, "false")
    if (inconclusive) exit
    for (i = 1; i <= n; i++) if (attempt[i] == 2) { print rec(i, "fail", 2, "false"); again[name[i] SUBSEP subtest[i] SUBSEP unit[i]] = 1 }
    if (!done2) exit
    for (i = 1; i <= n; i++) {
      k = name[i] SUBSEP subtest[i] SUBSEP unit[i]
      if (attempt[i] == 1 && !(k in again) && !(k in passed)) { print rec(i, "pass", 2, "true"); passed[k] = 1 }
    }
  }' > "fixtures/exunit/$1.golden.jsonl"
