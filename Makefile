PYTHON ?= python3

.PHONY: check

# Single check command (kiln and CI): byte-compile sources and run the unit tests.
check:
	@for d in criba verify; do if [ -d $$d ]; then $(PYTHON) -m compileall -q $$d || exit 1; fi; done
	@if ls tests/test_*.py >/dev/null 2>&1; then $(PYTHON) -m unittest discover -s tests -t . ; else echo "check: no tests yet"; fi
