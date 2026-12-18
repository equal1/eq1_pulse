# eq1_pulse Copilot Instructions

## Project Overview
**eq1_pulse** is a Python library (Python >=3.12) providing a uniform, portable intermediate representation (IR) for quantum pulse programs. It uses Pydantic models extensively for validation and serialization.

### Architecture: Three-Layer Model System
1. **Models Layer** (`src/eq1_pulse/models/`): Core Pydantic data models defining the pulse program IR
   - `base_models.py`: Base model hierarchy (`NoExtrasModel`, `FrozenModel`, `LeanModel`, `NestedWireModel`, `WrappedValueModel`)
   - `basic_types.py`: Fundamental types (`Duration`, `Frequency`, `Amplitude`, `Phase`, `Time`)
   - `pulse_types.py`: Pulse definitions (`SquarePulse`, `SinePulse`, `ArbitrarySampledPulse`, `ExternalPulse`)
   - `channel_ops.py`: Channel operations (`Play`, `Record`, `Wait`, `Barrier`, `SetFrequency`, `SetPhase`)
   - `data_ops.py`: Data operations (`VariableDecl`, `PulseDecl`, `Store`, `Discriminate`)
   - `control_flow.py`: Control structures (`Repetition`, `Iteration`, `Conditional`)
   - `sequence.py`: Implicit timing via `OpSequence` (earliest-possible-start-time scheduling)
   - `schedule.py`: Explicit timing via `Schedule` with relative positioning using reference points

2. **Builder Layer** (`src/eq1_pulse/builder/`): Context-manager-based DSL for constructing pulse programs
   - Global state in `_context_stack` tracks nested contexts (sequences/schedules)
   - `@contextmanager` decorators: `build_sequence()`, `build_schedule()`, `repeat()`, `for_()`, `if_()`
   - Operations return `OperationToken` in schedules for reference positioning (e.g., `ref_op=token, ref_pt="end"`)
   - Functions: `play()`, `record()`, `wait()`, `barrier()`, `measure()`, `set_frequency()`, etc.

3. **Utilities Layer** (`src/eq1_pulse/utilities/`): OpenAPI schema generation, unique naming

### Key Concepts
- **Sequences vs Schedules**: `OpSequence` has implicit timing; `Schedule` uses explicit relative timing with `RefPt` (start/end/center) and `RelTime`
- **OperationToken**: Returned by builder operations in schedule contexts; used for relative positioning instead of hardcoded names
- **Pulse Types**: NO Gaussian/DRAG pulses in models. Use `ArbitrarySampledPulse` or `ExternalPulse` instead
- **Type Coercion**: Models accept string/dict inputs (e.g., `"10us"`, `{"ns": 100}`) and auto-convert to proper types

## Development Workflow

### Environment Setup
```bash
conda activate eq1_pulse-dev  # REQUIRED before running any Python commands
# Create dev environment:
./setup/unix/create_dev_env.sh
```

### Running QA Checks
```bash
conda activate eq1_pulse-dev
./qa/run_all_qa.sh  # Runs pyright, mypy, pytest with coverage
python ci/run.py --env eq1_pulse-dev lint typecheck test  # CI's tasks, as CI runs them, in this env
```

### Individual Tools
```bash
conda run -n eq1_pulse-dev pyright src tests
conda run -n eq1_pulse-dev mypy src tests
conda run -n eq1_pulse-dev pytest tests  # Coverage in pyproject.toml
```

### Documentation
```bash
conda activate eq1_pulse-dev
cd docs && ./generate_html.sh  # Builds Sphinx HTML docs
cd docs && ./generate_pdf.sh   # Builds LaTeX/PDF docs
```

## Code Conventions

### Documentation (ReST/Sphinx)
- Use `:param name:` not `Args:`; `:return:` not `Returns:`; `:raises:` not `Raises:`
- Omit `:type:` directives (types inferred from annotations)
- Wrap Python keywords: `:obj:`None``, `:obj:`True``, `:obj:`False``
- Reference style: `:func:`func_name``, `:meth:`method_name``, `:class:`ClassName``, `:attr:`attr_name``
- Code blocks: Indent 4 spaces, preceded by `.. code-block:: python` with blank lines before/after
- Add blank line after section headers (Examples, Notes, etc.)

### Python Style
- Use `X | Y` in `isinstance()` calls, not `(X, Y)` (UP038 Ruff rule)
- Generic functions should use type parameters (UP047 Ruff rule)  -- instead of TypeVar; ParamSpec etc
- **CRITICAL: Blank lines MUST be completely empty** - NO spaces, tabs, or any whitespace on blank lines
   - ALSO STRIP ALL trailing whitespace
   - EXCEPT for Makefiles where it has semantic meaning
- **NO excessive blank lines**: Maximum 2 consecutive blank lines between top-level definitions; 1 blank line within functions/methods
- Line length: 120 chars (Ruff configured)
- Pydantic models: Inherit from base classes in `base_models.py`
- Use `TYPE_CHECKING` imports to avoid circular dependencies

## Markdown Conventions:
- When generating tables, please make sure the pipes (`|`) are aligned for better readability in raw markdown. Thank you please.

### Type Hints
- Models define `*Like` type aliases for flexible inputs (e.g., `DurationLike = Duration | dict[str, float] | str`)
- Use `@overload` for multiple constructor signatures in `TYPE_CHECKING` blocks
- Discriminated unions: operations are `{op_type: payload}` single-key objects selected by
  `OperationDiscriminator()` (`basic_types.py`); pulses and integrations stay flat and keep
  `Discriminator("pulse_type")` / `Discriminator("integration_type")`; references use
  `ReferenceDiscriminator()`

## Testing
- Tests in `tests/` mirror `src/` structure
- `pytest.ini_options` in `pyproject.toml`: `pythonpath = "src"`, `addopts` carries `--cov=src`
  plus quiet-output flags; do not add `--no-summary`, it hides failures and the coverage report
- Example files in `examples/` demonstrate builder API patterns

## CI/CD
- One GitHub Actions workflow, `.github/workflows/ci.yml`, on every push. Each job runs one task of `ci/run.py` on
  one Python version, the same script that runs the CI locally; the jobs come from `python ci/run.py --print-matrix`,
  so adding or moving a task is a change to `ci/run.py` alone.
  - `build`, `lint` (`ruff check`, `ruff format --check`): once, on `default-python`
  - `audit` (`Requires-Python`), `typecheck` (mypy, pyright), `test` (pytest): on every version in
    `[tool.eq1_pulse.ci]` of `pyproject.toml`; experimental versions don't block
  - `docs` (Sphinx, then published): on `main`, `docs-*` branches and `v*` tags
  - `ci-success`: needs all of the above; the one check branch protection should require
- Each job's conda env, `eq1_pulse-ci-pyXY` (`setup/conda_envs/conda_env.yaml` with `python=X.Y`), comes from the
  `.github/actions/ci-env` action, which caches it on the self-hosted runner.
- The whole CI locally: `python ci/run.py` (standard library only; any Python >= 3.11 with conda, e.g.
  `conda run -n base python ci/run.py`) builds the `eq1_pulse-ci-pyXY` envs and runs every task on every version;
  `--env NAME` runs in an existing env instead. Logs go to `.ci-local/`. Details: the module docstring of `ci/run.py`.
- Supported Python versions: change them in `[tool.eq1_pulse.ci]` only; `tests/ci/test_python_versions.py` checks
  every other place that names one.
- Pre-commit hooks: ruff (lint+format), mypy, trailing whitespace, nb-clean
- One ruff version: the `ruff` extra pins it, and `.pre-commit-config.yaml` uses the same `rev`; bump both together
  (`tests/ci/test_run.py` fails when they differ).

## Common Pitfalls
- **Conda activation**: IDE may not auto-activate `eq1_pulse-dev`; manually activate before terminal commands
   - ***use `conda activate eq1_pulse-dev` if the prompt does not show `(eq1_pulse-dev)`***
- **Builder context**: Operations must be inside `build_sequence()` or `build_schedule()` context managers
- **Schedule positioning**: Use `OperationToken` return values as `ref_op`, not hardcoded strings
- **Pulse types**: Don't assume Gaussian/DRAG exist—use `ArbitrarySampledPulse` or `ExternalPulse`
- **DO NOT USE `git checkout`**: when you have uncommitted changes in-flight. Use `git stash` instead to avoid losing changes. Handle untracked files carefully, do not try to stash everything, but save away the work safely.
