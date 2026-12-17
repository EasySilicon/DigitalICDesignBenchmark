export SKY_ENGINE ?= ../../../host/grade130.py
export WORK ?= /work
export REWARD ?= /logs/verifier/reward.txt
.PHONY: verify
verify:
	@python3.12 -B "$$SKY_ENGINE" T16 "$$WORK/rtl" --tests "$$PWD/trusted" --reward "$$REWARD"
