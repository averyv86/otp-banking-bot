.PHONY: test demo run web once build clean

test:
	python3 -m unittest discover -s tests -v

demo:
	python3 -m otpbot --demo

run:
	python3 -m otpbot

web:
	python3 -m otpbot --web

once:
	python3 -m otpbot --once

build:
	python3 -m build

clean:
	rm -rf data __pycache__ */__pycache__ .scratch .tmp build dist *.egg-info
