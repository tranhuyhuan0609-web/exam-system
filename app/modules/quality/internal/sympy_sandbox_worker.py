"""Isolated SymPy evaluator (guardrail H-02, spec section 6.3).

This file is a STANDALONE script, started only as::

    python -I sympy_sandbox_worker.py

It reads one JSON request ``{"expr": "<expression>"}`` on stdin and writes one JSON
result on stdout: ``{"ok": true, "value": "<decimal>"}`` or ``{"ok": false, "error": "<CODE>"}``
(plus an optional ``"detail"``).

Rules:
- It imports nothing from ``app``: under ``-I`` neither the script directory nor the cwd
  is on ``sys.path``.
- SymPy is imported lazily, only after the input has passed the whitelist and the
  ``RLIMIT_AS``/``RLIMIT_CPU`` limits are in place. Importing this file (e.g. from tests
  to exercise ``validate_expression``) therefore never loads SymPy.
- Parsing goes through ``parse_expr`` with a minimal global namespace whose
  ``__builtins__`` is empty. There is never a fallback to SymPy's generic string
  conversion: any failure is reported as an error result.
- Limits: POSIX ``RLIMIT_AS``/``RLIMIT_CPU`` on Linux; on Windows a Job Object with the same caps
  (process memory 256 MB, user CPU 5 s, no child processes), enforced by the kernel. When neither can be
  applied (or when not started with ``-I``) the worker refuses to evaluate anything and reports
  ``SANDBOX_WORKER_UNAVAILABLE``.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

MAX_EXPR_LEN = 500
MEMORY_LIMIT_BYTES = 256 * 1024 * 1024
CPU_LIMIT_SECONDS = 5
SIGNIFICANT_DIGITS = 15

ALLOWED_SYMPY_NAMES = frozenset(
    {
        "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "ln", "exp",
        "Abs", "pi", "E", "Rational", "x", "y", "z", "t", "n", "a", "b", "c", "k",
    }
)  # fmt: skip
FORBIDDEN_TOKENS = ("__", ";", "lambda")
IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
# Digits, letters, arithmetic operators, parentheses, comma (function arguments),
# dot (decimals) and whitespace. Quotes, brackets, braces, backslashes, '=', '@', '!',
# ':' and the like are never needed by a numeric expression.
ALLOWED_CHARS_RE = re.compile(r"[0-9A-Za-z_+\-*/^().,\s]*")

# Error codes (mirrored by sympy_runner.py, which must not import this file).
SANDBOX_WORKER_UNAVAILABLE = "SANDBOX_WORKER_UNAVAILABLE"
EXPR_LENGTH_EXCEEDED_OR_EMPTY = "EXPR_LENGTH_EXCEEDED_OR_EMPTY"
FORBIDDEN_SYNTAX_TOKEN = "FORBIDDEN_SYNTAX_TOKEN"
DISALLOWED_CHARACTER = "DISALLOWED_CHARACTER"
DISALLOWED_IDENTIFIER = "DISALLOWED_IDENTIFIER"
EXPRESSION_NOT_NUMERIC = "EXPRESSION_NOT_NUMERIC"
EXPRESSION_NOT_REAL = "EXPRESSION_NOT_REAL"
SANDBOX_RESOURCE_LIMIT = "SANDBOX_RESOURCE_LIMIT"
SANDBOX_PARSE_ERROR = "SANDBOX_PARSE_ERROR"
SANDBOX_BAD_REQUEST = "SANDBOX_BAD_REQUEST"


def _error(code: str, detail: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "error": code}
    if detail:
        result["detail"] = detail
    return result


def validate_expression(expr_raw: object) -> tuple[bool, dict[str, Any] | None, str]:
    """Whitelist check that needs no SymPy. Returns ``(ok, error_result, normalized_expr)``."""
    if not isinstance(expr_raw, str):
        return False, _error(SANDBOX_BAD_REQUEST, "expr must be a string"), ""
    expr = expr_raw.strip().replace("^", "**")
    if not expr or len(expr) > MAX_EXPR_LEN:
        return False, _error(EXPR_LENGTH_EXCEEDED_OR_EMPTY), expr
    if any(token in expr for token in FORBIDDEN_TOKENS):
        return False, _error(FORBIDDEN_SYNTAX_TOKEN), expr
    if not ALLOWED_CHARS_RE.fullmatch(expr):
        bad = sorted({ch for ch in expr if not ALLOWED_CHARS_RE.fullmatch(ch)})
        return False, _error(DISALLOWED_CHARACTER, "".join(bad)[:20]), expr
    disallowed = set(IDENTIFIER_RE.findall(expr)) - ALLOWED_SYMPY_NAMES
    if disallowed:
        return False, _error(DISALLOWED_IDENTIFIER, ",".join(sorted(disallowed))[:200]), expr
    return True, None, expr


_JOB_HANDLE: Any = None  # kept open for the life of the process: closing it would lift the limits


def _apply_windows_job_limits() -> bool:
    """Windows: put this process in a fresh Job Object with the same caps as the POSIX rlimits.

    The kernel enforces both: committed memory above ``MEMORY_LIMIT_BYTES`` fails the allocation (``MemoryError``)
    and user CPU time above ``CPU_LIMIT_SECONDS`` terminates the process (the runner maps the exit code to
    ``SANDBOX_RESOURCE_LIMIT``). Any API failure returns False, so the worker stays fail-closed (H-02).
    """
    global _JOB_HANDLE
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return False
    windll = getattr(ctypes, "WinDLL", None)
    if windll is None:
        return False

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]  # fmt: skip

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job_object_limit_process_time = 0x00000002
    job_object_limit_active_process = 0x00000008
    job_object_limit_process_memory = 0x00000100
    job_object_limit_die_on_unhandled_exception = 0x00000400
    job_object_limit_kill_on_job_close = 0x00002000
    job_object_extended_limit_information = 9

    try:
        kernel32 = windll("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = (
            job_object_limit_process_time
            | job_object_limit_active_process
            | job_object_limit_process_memory
            | job_object_limit_die_on_unhandled_exception
            | job_object_limit_kill_on_job_close
        )
        info.BasicLimitInformation.PerProcessUserTimeLimit = CPU_LIMIT_SECONDS * 10_000_000  # 100 ns units
        info.BasicLimitInformation.ActiveProcessLimit = 1  # the worker may not start any other process
        info.ProcessMemoryLimit = MEMORY_LIMIT_BYTES
        if not kernel32.SetInformationJobObject(
            job, job_object_extended_limit_information, ctypes.byref(info), ctypes.sizeof(info)
        ):
            return False
        if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            return False
    except (OSError, AttributeError, ValueError):
        return False
    _JOB_HANDLE = job
    return True


def apply_resource_limits() -> bool:
    """Cap memory and CPU time of this process: POSIX rlimits, or a Windows Job Object. False when neither works."""
    try:
        import resource
    except ImportError:
        return _apply_windows_job_limits() if sys.platform == "win32" else False
    try:
        # POSIX only: on Windows `import resource` fails above and the worker stays fail-closed (H-02).
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))  # type: ignore[attr-defined]
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_SECONDS, CPU_LIMIT_SECONDS))  # type: ignore[attr-defined]
    except (ValueError, OSError):
        return False
    return True


def _evaluate(expr: str) -> dict[str, Any]:
    """Parse and evaluate an already validated expression. Call only after the rlimits are set."""
    import sympy as sp  # type: ignore[import-untyped]
    from sympy.parsing.sympy_parser import parse_expr, standard_transformations  # type: ignore[import-untyped]

    # Minimal namespace: the whitelisted functions/constants plus the constructors that
    # the standard transformations emit (auto_number, auto_symbol, repeated_decimals,
    # factorial_notation). No builtins at all.
    global_dict: dict[str, Any] = {
        "__builtins__": {},
        "Integer": sp.Integer,
        "Float": sp.Float,
        "Rational": sp.Rational,
        "Symbol": sp.Symbol,
        "Function": sp.Function,
        "factorial": sp.factorial,
        "sqrt": sp.sqrt,
        "sin": sp.sin,
        "cos": sp.cos,
        "tan": sp.tan,
        "asin": sp.asin,
        "acos": sp.acos,
        "atan": sp.atan,
        "log": sp.log,
        "exp": sp.exp,
        "Abs": sp.Abs,
        "pi": sp.pi,
        "E": sp.E,
    }
    local_dict: dict[str, Any] = {"ln": sp.log}
    try:
        result = parse_expr(
            expr, local_dict=local_dict, global_dict=global_dict, transformations=standard_transformations
        )
        if not isinstance(result, sp.Expr):
            return _error(EXPRESSION_NOT_NUMERIC, type(result).__name__)
        if result.free_symbols:
            return _error(EXPRESSION_NOT_NUMERIC)
        value = sp.N(result, SIGNIFICANT_DIGITS)
        if not (value.is_number and value.is_real and value.is_finite):
            return _error(EXPRESSION_NOT_REAL)
        return {"ok": True, "value": str(value)}
    except (MemoryError, RecursionError) as exc:
        return _error(SANDBOX_RESOURCE_LIMIT, type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 - fail closed on anything the parser raises
        # H-02: never retry with a more permissive parser.
        return _error(SANDBOX_PARSE_ERROR, type(exc).__name__)


def handle_request(raw: str) -> dict[str, Any]:
    try:
        request = json.loads(raw)
    except (ValueError, TypeError):
        return _error(SANDBOX_BAD_REQUEST, "invalid JSON")
    if not isinstance(request, dict):
        return _error(SANDBOX_BAD_REQUEST, "request must be an object")
    ok, error, expr = validate_expression(request.get("expr"))
    if not ok:
        return error  # type: ignore[return-value]
    if not sys.flags.isolated:
        return _error(SANDBOX_WORKER_UNAVAILABLE, "worker must run under python -I")
    if not apply_resource_limits():
        return _error(SANDBOX_WORKER_UNAVAILABLE, "resource limits unavailable")
    return _evaluate(expr)


def main() -> int:
    raw = sys.stdin.read(MAX_EXPR_LEN * 8 + 1024)
    try:
        result = handle_request(raw)
    except MemoryError:
        result = _error(SANDBOX_RESOURCE_LIMIT, "MemoryError")
    sys.stdout.write(json.dumps(result))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
