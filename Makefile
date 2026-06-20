.PHONY: install playground run-ambient

install:
	agents-cli install

playground:
	agents-cli playground --port 8081

run-ambient:
	uv run uvicorn main:app --port 8080 --reload

generate-traces:
	uv run python tests/eval/generate_traces.py

grade:
	export $$(cat .env | grep -v '^#' | xargs) && agents-cli eval grade --traces artifacts/traces/generated_traces.json --config tests/eval/eval_config.yaml
