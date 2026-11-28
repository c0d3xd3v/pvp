.pragma library
// Stepping and formatting for NumberSpin.qml (no QML types, so pytest can
// load this file into a QJSEngine).

// Rounds away binary noise (0.1 + 0.2) without losing user precision.
function clean(x) {
    return Number(x.toPrecision(12))
}

function clamp(x, lo, hi) {
    return Math.min(hi, Math.max(lo, x))
}

// Rounded to 4 significant digits: what the field shows is what gets used.
function round4(x) {
    return x === 0 ? 0 : Number(x.toPrecision(4))
}

// One step of a NumberSpin, always from the current value x.
// relative: by `percent` of x — up multiplies by (1 + p), down divides by
// it, so up-then-down comes back to x. Otherwise linear by stepSize.
// big (Shift): 5x the step.
function step(x, dir, big, relative, stepSize, lo, hi, percent) {
    var next
    if (relative) {
        if (!(x > 0))
            x = lo > 0 ? lo : stepSize
        var f = 1 + (big ? 5 : 1) * percent / 100
        next = round4(dir > 0 ? x * f : x / f)
        if (next === x)                       // tiny percent on a rounded value
            next = round4(x + dir * Math.pow(10, Math.floor(Math.log10(x)) - 3))
    } else {
        next = clean(x + dir * (big ? 5 : 1) * stepSize)
    }
    return clamp(next, lo, hi)
}

// About 4 significant digits in plain decimal notation (Number.toString
// switches to 1e-7 style, which nobody wants to edit).
function format(x) {
    if (x === 0 || !isFinite(x)) return "0"
    var mag = Math.floor(Math.log10(Math.abs(x)))
    var decimals = Math.max(0, Math.min(9, 3 - mag))
    var s = x.toFixed(decimals)
    if (s.indexOf('.') >= 0)
        s = s.replace(/0+$/, "").replace(/\.$/, "")
    return s
}

// Text typed by the user; a comma counts as decimal point. NaN if invalid.
function parse(text) {
    var t = String(text).trim().replace(",", ".")
    if (!/^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(t))
        return NaN
    return Number(t)
}
