"""scripts/benchmark.py: its options are checked before anything is timed."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def benchmark():
    # A script, not a module of the package, so it is loaded from its file.
    spec = importlib.util.spec_from_file_location("benchmark", ROOT / "scripts" / "benchmark.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_defaults(benchmark):
    args = benchmark.parse_args([])
    assert (args.buffer, args.rate, args.repeat) == (1024, 48000, 100)


@pytest.mark.parametrize("option", ["buffer", "rate", "repeat"])
@pytest.mark.parametrize("value", ["0", "-1", "1.5", "abc"])
def test_an_option_that_is_not_a_whole_number_above_zero_is_refused(benchmark, capsys, option, value):
    # Zero or less used to end in a ZeroDivisionError, an empty range, or
    # statistics.median() of nothing, each as a traceback.
    with pytest.raises(SystemExit) as refused:
        benchmark.parse_args([f"--{option}", value])
    assert refused.value.code == 2
    assert f"argument --{option}" in capsys.readouterr().err


def test_a_short_run_times_every_scenario(benchmark, capsys):
    benchmark.main(["--buffer", "256", "--repeat", "2"])
    out = capsys.readouterr().out
    assert "256 samples at 48000 Hz" in out
    for name in benchmark.SCENARIOS:
        assert name in out
