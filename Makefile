.PHONY: example test

example:
	PYTHONPATH=src python3 -m grok_radar example

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

verify:
	bash scripts/verify.sh
