PYTHON ?= python3

.PHONY: check accept

# Single check command (kiln and CI): byte-compile sources and run the unit tests.
check:
	@for d in criba verify; do if [ -d $$d ]; then $(PYTHON) -m compileall -q $$d || exit 1; fi; done
	@if ls tests/test_*.py >/dev/null 2>&1; then $(PYTHON) -m unittest discover -s tests -t . ; else echo "check: no tests yet"; fi

# Single acceptance command (CONTRACT §16): C3-C13 under GNU time, then C14 with the peak RSS.
accept:
	@mkdir -p out
	@status=0; /usr/bin/time -v -o out/accept.time $(PYTHON) verify/accept.py || status=1; \
	$(PYTHON) verify/peak_rss.py out/accept.time 1048576 || status=1; \
	exit $$status
