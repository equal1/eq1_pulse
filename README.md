# Equal1 Pulse-level descriptions library

[![CI](https://github.com/equal1/eq1_pulse/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/equal1/eq1_pulse/actions/workflows/ci.yml)


This library is meant to provide a uniform and portable intermediate representation of pulse programs.

# Installation

Using PIP:

```
pip install eq1_pulse@git+https://github.com/equal1/eq1_pulse.git
```

# Development

CI (`.github/workflows/ci.yml`) runs the tasks of `ci/run.py`. Run them locally with conda and any Python >= 3.11:

```
python ci/run.py --env eq1_pulse-dev lint typecheck test   # some tasks, in the existing dev env
python ci/run.py                                           # every task, on every supported Python, in CI's envs
```

Logs go to `.ci-local/`. The module docstring of `ci/run.py` lists the tasks and options.
