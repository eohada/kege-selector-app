#!/usr/bin/env python3
"""Export and compare the Celery task contract used by a release bundle.

Run ``export`` inside an isolated candidate image (network disabled). The
report contains task names and signatures only; it never includes task
payloads, environment variables, or configuration values.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import json
import sys
from pathlib import Path
from typing import Any


class ContractError(ValueError):
    """Raised when task producers cannot be proven compatible."""


def _literal_payload_shape(node: ast.Call, method: str) -> tuple[int, tuple[str, ...]]:
    """Return positional count and keyword names without evaluating payloads."""
    if method == "delay":
        if any(keyword.arg is None for keyword in node.keywords):
            raise ContractError("dynamic **kwargs in Celery task producer")
        return len(node.args), tuple(sorted(keyword.arg for keyword in node.keywords))

    values: dict[str, ast.AST] = {}
    for keyword in node.keywords:
        if keyword.arg is None:
            raise ContractError("dynamic **kwargs in Celery task producer")
        if keyword.arg in {"args", "kwargs"}:
            values[keyword.arg] = keyword.value
    args_node = values.get("args")
    kwargs_node = values.get("kwargs")
    positional_count = 0
    keyword_names: tuple[str, ...] = ()
    if args_node is not None:
        if not isinstance(args_node, (ast.List, ast.Tuple)):
            raise ContractError("dynamic Celery apply_async args")
        positional_count = len(args_node.elts)
    if kwargs_node is not None:
        if not isinstance(kwargs_node, ast.Dict) or any(key is None for key in kwargs_node.keys):
            raise ContractError("dynamic Celery apply_async kwargs")
        if any(not isinstance(key, ast.Constant) or not isinstance(key.value, str) for key in kwargs_node.keys):
            raise ContractError("non-literal Celery apply_async keyword")
        keyword_names = tuple(sorted(key.value for key in kwargs_node.keys))  # type: ignore[union-attr]
    return positional_count, keyword_names


def _source_files(root: Path) -> list[Path]:
    result: list[Path] = []
    celery_app = root / "celery_app.py"
    if celery_app.is_file():
        result.append(celery_app)
    for package in (root / "app", root / "core"):
        if package.is_dir():
            result.extend(sorted(package.rglob("*.py")))
    return result


def _celery_task_modules(root: Path) -> list[str]:
    path = root / "celery_app.py"
    if not path.is_file():
        raise ContractError("candidate has no celery_app.py")
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise ContractError("candidate celery_app.py cannot be parsed") from exc
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id == "CELERY_TASK_MODULES" for target in targets):
            continue
        value = node.value
        if not isinstance(value, (ast.List, ast.Tuple)) or any(
            not isinstance(item, ast.Constant) or not isinstance(item.value, str) for item in value.elts
        ):
            raise ContractError("CELERY_TASK_MODULES must be a literal list of modules")
        return [item.value for item in value.elts]
    raise ContractError("candidate celery_app.py does not declare CELERY_TASK_MODULES")


def _is_task_decorator(node: ast.expr) -> tuple[bool, bool]:
    """Return (is_celery_task, bind) for a supported task decorator."""
    call = node if isinstance(node, ast.Call) else None
    target = call.func if call else node
    if not isinstance(target, ast.Attribute) or target.attr != "task":
        return False, False
    if not isinstance(target.value, (ast.Name, ast.Attribute)):
        return False, False
    if isinstance(target.value, ast.Name) and target.value.id not in {"celery", "app"}:
        return False, False
    if isinstance(target.value, ast.Attribute) and target.value.attr not in {"celery", "app"}:
        return False, False
    bound = False
    if call:
        for keyword in call.keywords:
            if keyword.arg == "bind" and isinstance(keyword.value, ast.Constant):
                bound = keyword.value.value is True
    return True, bound


def _function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef, bound: bool) -> inspect.Signature:
    args = node.args
    positional = list(args.posonlyargs) + list(args.args)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    if bound and positional and positional[0].arg in {"self", "cls"}:
        positional = positional[1:]
        defaults = defaults[1:]
    parameters: list[inspect.Parameter] = []
    for argument, default in zip(positional, defaults):
        kind = inspect.Parameter.POSITIONAL_ONLY if argument in args.posonlyargs else inspect.Parameter.POSITIONAL_OR_KEYWORD
        parameters.append(inspect.Parameter(
            argument.arg,
            kind,
            default=inspect.Parameter.empty if default is None else None,
        ))
    if args.vararg:
        parameters.append(inspect.Parameter(args.vararg.arg, inspect.Parameter.VAR_POSITIONAL))
    for argument, default in zip(args.kwonlyargs, args.kw_defaults):
        parameters.append(inspect.Parameter(
            argument.arg,
            inspect.Parameter.KEYWORD_ONLY,
            default=inspect.Parameter.empty if default is None else None,
        ))
    if args.kwarg:
        parameters.append(inspect.Parameter(args.kwarg.arg, inspect.Parameter.VAR_KEYWORD))
    return inspect.Signature(parameters)


def _task_definitions(root: Path) -> tuple[dict[str, str], dict[str, str]]:
    signatures: dict[str, str] = {}
    symbols: dict[str, str] = {}
    for module in _celery_task_modules(root):
        relative = Path(*module.split("."))
        candidates = [root / relative.with_suffix(".py"), root / relative / "__init__.py"]
        source = next((path for path in candidates if path.is_file()), None)
        if source is None:
            raise ContractError(f"registered task module is missing: {module}")
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        except (OSError, UnicodeError, SyntaxError) as exc:
            raise ContractError(f"registered task module cannot be parsed: {module}") from exc
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            decorators = [_is_task_decorator(value) for value in node.decorator_list]
            task_decorators = [value for value in decorators if value[0]]
            if not task_decorators:
                continue
            if len(task_decorators) != 1:
                raise ContractError(f"task has multiple Celery decorators: {module}.{node.name}")
            _, bound = task_decorators[0]
            task_name = f"{module}.{node.name}"
            decorator = next(
                value for value in node.decorator_list if _is_task_decorator(value)[0]
            )
            if isinstance(decorator, ast.Call):
                for keyword in decorator.keywords:
                    if keyword.arg == "name":
                        if not isinstance(keyword.value, ast.Constant) or not isinstance(keyword.value.value, str):
                            raise ContractError(f"task name must be a literal string: {module}.{node.name}")
                        task_name = keyword.value.value
            signature_text = str(_function_signature(node, bound))
            if task_name in signatures and signatures[task_name] != signature_text:
                raise ContractError(f"duplicate Celery task name has conflicting signatures: {task_name}")
            signatures[task_name] = signature_text
            symbols[f"{module}.{node.name}"] = task_name
    if not signatures:
        raise ContractError("candidate registered no statically declared Celery tasks")
    return signatures, symbols


def _task_imports(root: Path) -> dict[str, set[str]]:
    aliases: dict[str, set[str]] = {}
    for path in _source_files(root):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeError, SyntaxError) as exc:
            raise ContractError(f"cannot parse task producer source: {path.name}") from exc
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            module = node.module
            for alias in node.names:
                local_name = alias.asname or alias.name
                aliases.setdefault(local_name, set()).add(f"{module}.{alias.name}")
    return aliases


def _producers(root: Path, task_signatures: dict[str, str], task_symbols: dict[str, str]) -> list[dict[str, Any]]:
    aliases = _task_imports(root)
    producers: list[dict[str, Any]] = []
    for path in _source_files(root):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeError, SyntaxError) as exc:
            raise ContractError(f"cannot parse task producer source: {path.name}") from exc
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            method = node.func.attr
            if method not in {"delay", "apply_async", "send_task"}:
                continue
            task_name: str | None = None
            if method == "send_task":
                if not isinstance(node.func.value, ast.Name) or not node.args:
                    continue
                task_arg = node.args[0]
                if not isinstance(task_arg, ast.Constant) or not isinstance(task_arg.value, str):
                    raise ContractError(f"dynamic Celery send_task name in {path.name}:{node.lineno}")
                task_name = task_arg.value
                producer_method = "send_task"
                adjusted = ast.Call(func=node.func, args=node.args[1:], keywords=node.keywords)
                positional, keyword_names = _literal_payload_shape(adjusted, "apply_async")
            else:
                if not isinstance(node.func.value, ast.Name):
                    continue
                imported = aliases.get(node.func.value.id, set())
                if not imported:
                    continue
                canonical = {task_symbols[item] for item in imported if item in task_symbols}
                if len(canonical) != 1:
                    raise ContractError(f"Celery task import is ambiguous in {path.name}:{node.lineno}")
                task_name = canonical.pop()
                producer_method = method
                positional, keyword_names = _literal_payload_shape(node, method)
            signature_text = task_signatures.get(task_name)
            if signature_text is None:
                raise ContractError(f"producer task is not registered: {task_name}")
            try:
                bound = _parse_signature(signature_text).bind(
                    *([object()] * positional), **{name: object() for name in keyword_names}
                )
            except (TypeError, ValueError) as exc:
                raise ContractError(
                    f"producer payload shape is incompatible with {task_name} at {path.name}:{node.lineno}"
                ) from exc
            producers.append({
                "task": task_name,
                "method": producer_method,
                "positional_count": positional,
                "keyword_names": list(keyword_names),
                "bound_parameters": list(bound.arguments),
                "source": f"{path.relative_to(root).as_posix()}:{node.lineno}",
            })
    return sorted(producers, key=lambda value: (value["task"], value["source"], value["method"]))


def _parse_signature(value: str) -> inspect.Signature:
    """Parse the normalized ``str(inspect.signature(...))`` safely."""
    try:
        node = ast.parse(f"def _f{value}:\n    pass\n").body[0]
    except SyntaxError as exc:
        raise ValueError("unsupported task signature") from exc
    assert isinstance(node, ast.FunctionDef)
    args = node.args
    parameters: list[inspect.Parameter] = []
    positional = list(args.posonlyargs) + list(args.args)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for argument, default in zip(positional, defaults):
        kind = inspect.Parameter.POSITIONAL_ONLY if argument in args.posonlyargs else inspect.Parameter.POSITIONAL_OR_KEYWORD
        parameters.append(inspect.Parameter(
            argument.arg,
            kind,
            default=inspect.Parameter.empty if default is None else None,
        ))
    if args.vararg:
        parameters.append(inspect.Parameter(args.vararg.arg, inspect.Parameter.VAR_POSITIONAL))
    for argument, default in zip(args.kwonlyargs, args.kw_defaults):
        parameters.append(inspect.Parameter(
            argument.arg,
            inspect.Parameter.KEYWORD_ONLY,
            default=inspect.Parameter.empty if default is None else None,
        ))
    if args.kwarg:
        parameters.append(inspect.Parameter(args.kwarg.arg, inspect.Parameter.VAR_KEYWORD))
    return inspect.Signature(parameters)


def export_contract(root: Path) -> dict[str, Any]:
    signatures, task_symbols = _task_definitions(root)
    producers = _producers(root, signatures, task_symbols)
    beat: list[dict[str, Any]] = []
    celery_app = root / "celery_app.py"
    tree = ast.parse(celery_app.read_text(encoding="utf-8"), filename=str(celery_app))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        entry = {
            key.value: value
            for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
        task_node = entry.get("task")
        if not isinstance(task_node, ast.Constant) or not isinstance(task_node.value, str):
            continue
        task_name = task_node.value
        args_node = entry.get("args")
        kwargs_node = entry.get("kwargs")
        if args_node is None:
            args = []
        elif isinstance(args_node, (ast.List, ast.Tuple)):
            args = args_node.elts
        else:
            raise ContractError(f"Beat payload is dynamic: {task_name}")
        if kwargs_node is None:
            kwargs: dict[str, ast.AST] = {}
        elif isinstance(kwargs_node, ast.Dict) and all(isinstance(key, ast.Constant) and isinstance(key.value, str) for key in kwargs_node.keys):
            kwargs = {key.value: value for key, value in zip(kwargs_node.keys, kwargs_node.values)}  # type: ignore[union-attr]
        else:
            raise ContractError(f"Beat payload is dynamic: {task_name}")
        signature_text = signatures.get(task_name)
        if signature_text is None:
            raise ContractError(f"Beat task is not registered: {task_name}")
        try:
            bound = _parse_signature(signature_text).bind(
                *([object()] * len(args)), **{key: object() for key in kwargs}
            )
        except (TypeError, ValueError) as exc:
            raise ContractError(f"Beat payload is incompatible with {task_name}") from exc
        beat.append({
            "entry": task_name,
            "task": task_name,
            "positional_count": len(args),
            "keyword_names": sorted(kwargs),
            "bound_parameters": list(bound.arguments),
        })
    report = {
        "schema_version": 1,
        "tasks": signatures,
        "web_producers": producers,
        "beat_producers": beat,
    }
    normalized = {
        "schema_version": report["schema_version"],
        "tasks": report["tasks"],
        "web_producers": [
            {key: value for key, value in producer.items() if key != "source"}
            for producer in producers
        ],
        "beat_producers": beat,
    }
    report["contract_sha256"] = hashlib.sha256(
        json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return report


def check_compatibility(producers: dict[str, Any], worker: dict[str, Any]) -> None:
    worker_tasks = worker.get("tasks")
    if not isinstance(worker_tasks, dict):
        raise ContractError("worker contract has no task signature map")
    if producers.get("schema_version") != 1 or worker.get("schema_version") != 1:
        raise ContractError("unsupported task contract schema version")
    for section in ("web_producers", "beat_producers"):
        values = producers.get(section)
        if not isinstance(values, list):
            raise ContractError(f"producer contract is missing {section}")
        for producer in values:
            task_name = producer.get("task")
            signature_text = worker_tasks.get(task_name)
            if not isinstance(signature_text, str):
                raise ContractError(f"target worker does not register required task: {task_name}")
            try:
                bound = _parse_signature(signature_text).bind(
                    *([object()] * int(producer["positional_count"])),
                    **{name: object() for name in producer["keyword_names"]},
                )
            except (TypeError, ValueError, KeyError) as exc:
                raise ContractError(f"target worker payload contract differs for {task_name}") from exc
            if producer.get("bound_parameters") != list(bound.arguments):
                raise ContractError(f"target worker parameter mapping differs for {task_name}")


def check_bidirectional_compatibility(left: dict[str, Any], right: dict[str, Any]) -> None:
    """Require both deployments to accept the other's web and Beat payloads."""
    check_compatibility(left, right)
    check_compatibility(right, left)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-worker", type=Path, help="compare this export with the candidate producer export")
    parser.add_argument("--compare-contract", type=Path, help="require bidirectional compatibility with another export")
    args = parser.parse_args()
    try:
        report = export_contract(args.source_root.resolve())
        if args.check_worker and args.compare_contract:
            raise ContractError("use only one compatibility comparison mode")
        if args.check_worker:
            worker = json.loads(args.check_worker.read_text(encoding="utf-8"))
            check_compatibility(report, worker)
        if args.compare_contract:
            peer = json.loads(args.compare_contract.read_text(encoding="utf-8"))
            check_bidirectional_compatibility(report, peer)
        encoded = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        if args.output:
            args.output.write_text(encoded, encoding="utf-8")
        else:
            print(encoded, end="")
    except (ContractError, OSError, json.JSONDecodeError) as exc:
        print(f"Runtime task contract rejected: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
