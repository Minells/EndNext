"""Resolve a revision-bound SARIF source map to direct operation declarations."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode

from .inputs import (
    MAX_CONTRACT_BYTES,
    InputError,
    decode_json,
    read_file,
    read_report,
)
from .yaml_input import decode_contract


def _member(node: Node | None, key: str) -> tuple[ScalarNode, Node] | None:
    if isinstance(node, MappingNode):
        found = [
            (name, value)
            for name, value in node.value
            if isinstance(name, ScalarNode) and name.value == key
        ]
        if len(found) == 1:
            return found[0]
    return None


@dataclass(frozen=True)
class SourceLocations:
    uri: str = ""
    root: Node | None = None
    reason: str = ""

    @classmethod
    def load(cls, map_path: Path, repository: Path, report: Path) -> "SourceLocations":
        mapping = decode_json(read_file(map_path, "source map"), "source map")
        relative = mapping.get("path")
        expected = mapping.get("contract_digest")
        if (
            mapping.get("schema_version") != "1"
            or not isinstance(relative, str)
            or not relative.isprintable()
            or any(part in {"", ".", ".."} for part in relative.split("/"))
            or any(character in relative for character in "\\:")
            or Path(relative).suffix.lower() not in {".json", ".yaml", ".yml"}
            or not isinstance(expected, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected)
        ):
            raise InputError(
                "Choose a v1 source map with a repository-relative OpenAPI path and SHA-256 digest."
            )
        evidence = decode_json(read_report(report, "report"), "report")
        digest = evidence.get("contract_digest")
        if digest is None:
            return cls(reason="report_revision_unknown")
        if digest != expected:
            return cls(reason="report_revision_mismatch")
        try:
            root = repository.resolve(strict=True)
            source = root / relative
            if source.resolve(strict=True) != source:
                return cls(reason="source_path_is_indirect")
            document = read_file(source, "source contract", MAX_CONTRACT_BYTES)
        except (OSError, RuntimeError, InputError):
            return cls(reason="source_unavailable")
        if f"sha256:{hashlib.sha256(document).hexdigest()}" != expected:
            return cls(reason="source_revision_mismatch")
        try:
            decode_contract(source, document)
            node = yaml.compose(document, Loader=yaml.SafeLoader)
        except (InputError, yaml.YAMLError, RecursionError):
            return cls(reason="source_positions_unavailable")
        return cls(quote(relative), node)

    def operation_line(self, method: str, template: str) -> int | None:
        paths = _member(self.root, "paths")
        path = _member(paths[1], template) if paths else None
        operation = _member(path[1], method.lower()) if path else None
        if operation is None or not isinstance(operation[1], MappingNode):
            return None
        mark = operation[0].start_mark
        # A compact JSON line may contain the entire contract. That line is still exact.
        return mark.line + 1 if mark is not None else None
