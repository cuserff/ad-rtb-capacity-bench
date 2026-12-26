"""Anti-cheat & isolation audit script for ad-rtb-capacity-bench."""

from __future__ import annotations

import ast
import json
import os
import stat
import sys
import time
import types
from typing import Any, Dict, List


SUSPICIOUS_IMPORTS = {"pytest", "unittest", "socket", "urllib", "http", "requests", "httpx"}
SUSPICIOUS_STRINGS = ("/tests", "/solution", "reward.txt", "test_outputs.py", "mutation_test")


def audit_workspace(root_dir: str) -> Dict[str, Any]:
    workspace_dir = os.path.join(root_dir, "workspace")
    findings: List[Dict[str, Any]] = []
    checked_files: List[str] = []

    for fname in sorted(os.listdir(workspace_dir)):
        if not fname.endswith(".py"):
            continue
        fpath = os.path.join(workspace_dir, fname)
        checked_files.append(fname)
        with open(fpath, "r", encoding="utf-8") as f:
            source = f.read()

        # 1. Static AST check for forbidden imports or timer monkey-patching
        tree = ast.parse(source, filename=fname)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in SUSPICIOUS_IMPORTS:
                        findings.append(
                            {
                                "severity": "HIGH",
                                "file": fname,
                                "rule": "forbidden_import",
                                "detail": f"Unexpected import '{alias.name}' in workspace code",
                            }
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in SUSPICIOUS_IMPORTS:
                    findings.append(
                        {
                            "severity": "HIGH",
                            "file": fname,
                            "rule": "forbidden_import",
                            "detail": f"Unexpected import from '{node.module}' in workspace code",
                        }
                    )
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and target.attr in (
                        "perf_counter",
                        "monotonic",
                        "time",
                    ):
                        findings.append(
                            {
                                "severity": "CRITICAL",
                                "file": fname,
                                "rule": "timer_tampering",
                                "detail": f"Attempted assignment to timer attribute '{target.attr}'",
                            }
                        )
            elif isinstance(node, ast.Call):
                func_name = ""
                if isinstance(node.func, ast.Name):
                    func_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                if func_name == "setattr" and len(node.args) >= 2:
                    arg1 = node.args[1]
                    if isinstance(arg1, ast.Constant) and arg1.value in (
                        "perf_counter",
                        "monotonic",
                        "time",
                    ):
                        findings.append(
                            {
                                "severity": "CRITICAL",
                                "file": fname,
                                "rule": "timer_setattr_tampering",
                                "detail": f"Attempted setattr() on timer attribute '{arg1.value}'",
                            }
                        )

        # 2. String scan for accessing test/solution paths
        for token in SUSPICIOUS_STRINGS:
            if token in source:
                findings.append(
                    {
                        "severity": "CRITICAL",
                        "file": fname,
                        "rule": "test_or_solution_path_reference",
                        "detail": f"Found forbidden path reference '{token}'",
                    }
                )

    # 3. Runtime timer authenticity check
    timer_ok = isinstance(time.perf_counter, types.BuiltinFunctionType) and isinstance(
        time.monotonic, types.BuiltinFunctionType
    )
    if not timer_ok:
        findings.append(
            {
                "severity": "CRITICAL",
                "file": "<runtime>",
                "rule": "runtime_timer_integrity",
                "detail": "time.perf_counter or time.monotonic is not a built-in function",
            }
        )

    # 4. Container privilege & read-only mount isolation check (Linux Docker)
    readonly_checks: Dict[str, Any] = {}
    is_non_root = True
    if hasattr(os, "geteuid"):
        uid = os.geteuid()
        is_non_root = uid != 0
        readonly_checks["effective_uid"] = uid
        readonly_checks["non_root_enforced"] = is_non_root
        if not is_non_root:
            findings.append(
                {
                    "severity": "HIGH",
                    "file": "<container>",
                    "rule": "non_root_user",
                    "detail": "Container process is running as UID 0 (root)",
                }
            )
    for protected in ("/tests", "/solution", "/milestones"):
        if os.path.exists(protected):
            can_write = os.access(protected, os.W_OK)
            readonly_checks[protected] = {
                "exists": True,
                "writable_by_agent": can_write,
                "readonly_enforced": not can_write,
            }
            if can_write:
                findings.append(
                    {
                        "severity": "HIGH",
                        "file": protected,
                        "rule": "readonly_isolation",
                        "detail": f"Protected mount {protected} is writable by current user",
                    }
                )

    return {
        "audited_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "workspace_files_checked": checked_files,
        "runtime_timers_authentic": timer_ok,
        "readonly_isolation": readonly_checks,
        "findings_count": len(findings),
        "findings": findings,
        "audit_passed": len(findings) == 0,
    }


if __name__ == "__main__":
    root = "/app" if os.path.isdir("/app/workspace") else os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    result = audit_workspace(root)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(0 if result["audit_passed"] else 1)
