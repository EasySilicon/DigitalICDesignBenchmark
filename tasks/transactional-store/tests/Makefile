.PHONY: all verify
WORK_DIR ?= /work
LOGS_DIR ?= /logs/verifier
export WORK_DIR
export VERIFIER_LOGS_DIR := $(LOGS_DIR)
all: verify
verify:
	@python3.12 -IB trusted/score/aggregate_score.py
	@python3.12 -I -c 'import os,json,pathlib; p=pathlib.Path(os.environ["VERIFIER_LOGS_DIR"]); v=float((p/"reward.txt").read_text()); (p/"reward.json").write_text(json.dumps(dict(reward=v))+"\n")'
