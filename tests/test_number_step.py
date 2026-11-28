"""Stepping/formatting of the QML NumberSpin (qml/numberstep.js), run in a QJSEngine."""
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "src" / "pvp" / "qml" / "numberstep.js"


@pytest.fixture(scope="module")
def js(qapp):
    from PySide6.QtQml import QJSEngine
    engine = QJSEngine()
    # .pragma is for QML imports only; evaluate the rest as a plain script
    engine.evaluate(JS.read_text().replace(".pragma library", ""), str(JS))

    def call(name, *args):
        result = engine.globalObject().property(name).call(list(args))
        assert not result.isError(), result.toString()
        return result.toVariant()
    call.engine = engine
    return call


def steps(js, x, dir, n, **kw):
    out = []
    for _ in range(n):
        x = js("step", x, dir, kw.get("big", False), kw.get("relative", True),
               kw.get("stepSize", 1.0), kw.get("lo", 0.0), kw.get("hi", 1e12),
               kw.get("percent", 2.0))
        out.append(x)
    return out


def test_relative_steps_start_from_the_current_value(js):
    assert steps(js, 1.731, 1, 3) == [1.766, 1.801, 1.837]        # +2 % each
    assert steps(js, 1.731, -1, 1) == [1.697]
    assert steps(js, 1.731, 1, 1, big=True) == [1.904]            # Shift: +10 %
    assert steps(js, 0.006924, -1, 1) == [0.006788]


def test_relative_up_then_down_comes_back(js):
    for x in [1.731, 0.006924, 123.4, 9.99]:
        up = steps(js, x, 1, 5)[-1]
        assert steps(js, up, -1, 5)[-1] == x


def test_relative_steps_never_get_stuck(js):
    assert steps(js, 1000, 1, 1, percent=0.01) == [1001]          # below display precision


def test_linear_steps_and_clamping(js):
    assert steps(js, 10, 1, 2, relative=False) == [11, 12]
    assert steps(js, 10.5, 1, 1, relative=False) == [11.5]        # no snapping to the grid
    assert steps(js, 1.0, 1, 3, relative=False, stepSize=0.05) == [1.05, 1.1, 1.15]
    assert steps(js, 10, 1, 1, relative=False, big=True) == [15]
    assert steps(js, 99, 1, 3, relative=False, hi=100) == [100, 100, 100]
    assert steps(js, 0.16, -1, 4, lo=0.15) == [0.1569, 0.1538, 0.1508, 0.15]
    assert steps(js, 0.0, 1, 1, lo=0.001) == [0.00102]            # relative needs x > 0


def test_format_and_parse(js):
    assert js("format", 12.3456) == "12.35"
    assert js("format", 0.00012346) == "0.0001235"
    assert js("format", 2000.0) == "2000"
    assert js("parse", "1,5") == 1.5 and js("parse", " 2e-3 ") == 0.002
    import math
    assert math.isnan(js("parse", "abc")) and math.isnan(js("parse", "1.2.3"))
