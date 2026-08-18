.PHONY: install test demo app live-discovery replay validate clean

install:
	python -m pip install -e ".[dev,openai]"
	python -m playwright install chromium

test:
	pytest

demo:
	capability-runtime demo

app:
	capability-runtime demo-app

live-discovery:
	bash scripts/run_live_discovery.sh

replay:
	bash scripts/run_replay.sh

validate:
	capability-runtime validate artifacts/open-subaccount.yaml

clean:
	rm -rf .pytest_cache .ruff_cache build dist
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
