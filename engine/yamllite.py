"""Subconjunto de YAML suficiente para el modelo de caso y los flujos de Maestro.

Solo biblioteca estandar. Admite mapas y secuencias en bloque, mapas y secuencias
en linea (`{a: b}`, `[a, b]`), escalares entre comillas y comentarios. Conserva
la linea de cada clave e indice para que el validador pueda citar archivo y linea.
No implementa anclas, alias, escalares multilinea ni etiquetas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class YamlError(ValueError):
    """Error de sintaxis con linea del archivo."""

    def __init__(self, message: str, line: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass
class YamlDocument:
    data: Any
    lines: dict[tuple, int] = field(default_factory=dict)

    def line_of(self, *path: object) -> int:
        return self.lines.get(tuple(path), 0)


@dataclass(frozen=True)
class _Line:
    indent: int
    text: str
    number: int


_ESCAPES = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    '"': '"',
    "\\": "\\",
    "/": "/",
    " ": " ",
}


def _strip_comment(raw: str) -> str:
    quote = ""
    escaped = False
    for index, char in enumerate(raw):
        if quote == '"':
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quote = ""
            continue
        if quote == "'":
            if char == "'":
                quote = ""
            continue
        if char in ('"', "'"):
            quote = char
            continue
        if char == "#" and (index == 0 or raw[index - 1] in " \t"):
            return raw[:index]
    return raw


def _split_key(text: str) -> tuple[str, str] | None:
    quote = ""
    escaped = False
    depth = 0
    for index, char in enumerate(text):
        if quote:
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in ('"', "'"):
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif char == ":" and depth == 0:
            if index + 1 == len(text) or text[index + 1] in " \t":
                key = text[:index].strip()
                if not key:
                    return None
                if len(key) >= 2 and key[0] == key[-1] and key[0] in ('"', "'"):
                    key = key[1:-1]
                return key, text[index + 1 :].strip()
    return None


def _is_sequence(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _unquote(text: str, line: int) -> str:
    if text[0] == "'":
        if not text.endswith("'") or len(text) < 2:
            raise YamlError("comilla simple sin cerrar", line)
        return text[1:-1].replace("''", "'")
    if not text.endswith('"') or len(text) < 2:
        raise YamlError("comilla doble sin cerrar", line)
    body = text[1:-1]
    result: list[str] = []
    index = 0
    while index < len(body):
        char = body[index]
        if char != "\\":
            result.append(char)
            index += 1
            continue
        index += 1
        if index >= len(body):
            raise YamlError("escape incompleto", line)
        code = body[index]
        if code == "u":
            digits = body[index + 1 : index + 5]
            try:
                result.append(chr(int(digits, 16)))
            except ValueError as exc:
                raise YamlError(f"escape unicode invalido: {digits}", line) from exc
            index += 5
            continue
        result.append(_ESCAPES.get(code, code))
        index += 1
    return "".join(result)


def _scalar(text: str, line: int) -> Any:
    text = text.strip()
    if not text:
        return None
    if text[0] in "{[":
        parser = _FlowParser(text, line)
        value = parser.parse()
        parser.finish()
        return value
    if text[0] in ('"', "'"):
        return _unquote(text, line)
    lowered = text.lower()
    if lowered in ("null", "~"):
        return None
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    try:
        if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
            return int(text)
        return float(text)
    except ValueError:
        return text


class _FlowParser:
    def __init__(self, text: str, line: int) -> None:
        self.text = text
        self.line = line
        self.index = 0

    def _skip(self) -> None:
        while self.index < len(self.text) and self.text[self.index] in " \t\r\n":
            self.index += 1

    def _peek(self) -> str:
        self._skip()
        return self.text[self.index] if self.index < len(self.text) else ""

    def _expect(self, char: str) -> None:
        if self._peek() != char:
            raise YamlError(f"se esperaba '{char}'", self.line)
        self.index += 1

    def parse(self) -> Any:
        char = self._peek()
        if char == "{":
            return self._mapping()
        if char == "[":
            return self._sequence()
        return self._atom()

    def finish(self) -> None:
        self._skip()
        if self.index != len(self.text):
            raise YamlError(
                f"texto sobrante en valor en linea: {self.text[self.index:]!r}", self.line
            )

    def _atom(self) -> Any:
        self._skip()
        start = self.index
        quote = ""
        while self.index < len(self.text):
            char = self.text[self.index]
            if quote:
                if quote == '"' and char == "\\":
                    self.index += 2
                    continue
                if char == quote:
                    quote = ""
                self.index += 1
                continue
            if char in ('"', "'"):
                quote = char
                self.index += 1
                continue
            if char in ",]}":
                break
            self.index += 1
        return _scalar(self.text[start : self.index], self.line)

    def _key(self) -> str:
        self._skip()
        start = self.index
        if self._peek() in ('"', "'"):
            quote = self.text[self.index]
            self.index += 1
            while self.index < len(self.text):
                char = self.text[self.index]
                if quote == '"' and char == "\\":
                    self.index += 2
                    continue
                if char == quote:
                    self.index += 1
                    break
                self.index += 1
            return _unquote(self.text[start : self.index], self.line)
        while self.index < len(self.text) and self.text[self.index] not in ":,}":
            self.index += 1
        return self.text[start : self.index].strip()

    def _mapping(self) -> dict:
        result: dict[str, Any] = {}
        self._expect("{")
        if self._peek() == "}":
            self.index += 1
            return result
        while True:
            key = self._key()
            if not key:
                raise YamlError("clave vacia en mapa en linea", self.line)
            self._expect(":")
            result[key] = self.parse()
            char = self._peek()
            if char == ",":
                self.index += 1
                continue
            self._expect("}")
            return result

    def _sequence(self) -> list:
        result: list[Any] = []
        self._expect("[")
        if self._peek() == "]":
            self.index += 1
            return result
        while True:
            result.append(self.parse())
            char = self._peek()
            if char == ",":
                self.index += 1
                continue
            self._expect("]")
            return result


def _prepare(text: str) -> list[_Line]:
    prepared: list[_Line] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        expanded = _strip_comment(raw).rstrip()
        if not expanded.strip():
            continue
        stripped = expanded.lstrip(" ")
        indent = len(expanded) - len(stripped)
        if "\t" in expanded[:indent]:
            raise YamlError("sangria con tabulador", number)
        if stripped in ("---", "..."):
            continue
        prepared.append(_Line(indent=indent, text=stripped, number=number))
    return prepared


class _Parser:
    def __init__(self, text: str) -> None:
        self.lines = _prepare(text)
        self.lines_map: dict[tuple, int] = {}

    def parse(self) -> YamlDocument:
        if not self.lines:
            return YamlDocument(data=None, lines={})
        data, index = self._block(0, self.lines[0].indent, ())
        if index != len(self.lines):
            raise YamlError("sangria inconsistente", self.lines[index].number)
        return YamlDocument(data=data, lines=self.lines_map)

    def _block(self, index: int, indent: int, path: tuple) -> tuple[Any, int]:
        if _is_sequence(self.lines[index].text):
            return self._sequence(index, indent, path)
        return self._mapping(index, indent, path, {})

    def _mapping(
        self, index: int, indent: int, path: tuple, result: dict
    ) -> tuple[dict, int]:
        while index < len(self.lines):
            line = self.lines[index]
            if line.indent != indent:
                if line.indent < indent:
                    break
                raise YamlError("sangria inconsistente", line.number)
            if _is_sequence(line.text):
                break
            split = _split_key(line.text)
            if split is None:
                raise YamlError(f"se esperaba 'clave: valor': {line.text!r}", line.number)
            key, rest = split
            child_path = path + (key,)
            self.lines_map[child_path] = line.number
            index += 1
            if rest:
                result[key] = _scalar(rest, line.number)
                continue
            if index < len(self.lines) and self.lines[index].indent > indent:
                value, index = self._block(index, self.lines[index].indent, child_path)
            elif (
                index < len(self.lines)
                and self.lines[index].indent == indent
                and _is_sequence(self.lines[index].text)
            ):
                value, index = self._sequence(index, indent, child_path)
            else:
                value = None
            result[key] = value
        return result, index

    def _sequence(self, index: int, indent: int, path: tuple) -> tuple[list, int]:
        items: list[Any] = []
        while index < len(self.lines):
            line = self.lines[index]
            if line.indent != indent or not _is_sequence(line.text):
                if line.indent <= indent:
                    break
                raise YamlError("sangria inconsistente", line.number)
            rest = line.text[1:].lstrip()
            item_path = path + (len(items),)
            self.lines_map[item_path] = line.number
            index += 1
            if not rest:
                if index < len(self.lines) and self.lines[index].indent > indent:
                    value, index = self._block(index, self.lines[index].indent, item_path)
                else:
                    value = None
                items.append(value)
                continue
            split = _split_key(rest)
            if split is None:
                items.append(_scalar(rest, line.number))
                continue
            key, inline = split
            mapping: dict[str, Any] = {}
            key_path = item_path + (key,)
            self.lines_map[key_path] = line.number
            if inline:
                mapping[key] = _scalar(inline, line.number)
            elif index < len(self.lines) and self.lines[index].indent > indent:
                mapping[key], index = self._block(index, self.lines[index].indent, key_path)
            else:
                mapping[key] = None
            if index < len(self.lines) and self.lines[index].indent > indent:
                mapping, index = self._mapping(
                    index, self.lines[index].indent, item_path, mapping
                )
            items.append(mapping)
        return items, index


def loads(text: str) -> YamlDocument:
    """Parsea el subconjunto documentado y devuelve datos y mapa de lineas."""
    return _Parser(text).parse()


def load(path) -> YamlDocument:
    return loads(path.read_text(encoding="utf-8"))


def _needs_quotes(text: str) -> bool:
    if not text:
        return True
    if text != text.strip():
        return True
    if text[0] in "-?:,[]{}#&*!|>'\"%@`":
        return True
    if ": " in text or " #" in text or "\n" in text or "\t" in text:
        return True
    lowered = text.lower()
    if lowered in ("null", "~", "true", "false", "yes", "no", "on", "off"):
        return True
    try:
        float(text)
        return True
    except ValueError:
        return False


def _scalar_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if _needs_quotes(text):
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'
    return text


def dumps(data: Any) -> str:
    """Emite un documento en bloque, determinista y sin comentarios."""
    lines: list[str] = []
    _emit(data, 0, lines)
    return "\n".join(lines) + "\n"


def _emit(value: Any, indent: int, lines: list[str]) -> None:
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            lines.append(f"{pad}{{}}")
            return
        for key, item in value.items():
            if isinstance(item, dict):
                if not item:
                    lines.append(f"{pad}{key}: {{}}")
                else:
                    lines.append(f"{pad}{key}:")
                    _emit(item, indent + 2, lines)
            elif isinstance(item, list):
                if not item:
                    lines.append(f"{pad}{key}: []")
                else:
                    lines.append(f"{pad}{key}:")
                    _emit(item, indent + 2, lines)
            else:
                lines.append(f"{pad}{key}: {_scalar_text(item)}")
        return
    if isinstance(value, list):
        if not value:
            lines.append(f"{pad}[]")
            return
        for item in value:
            if isinstance(item, dict):
                if not item:
                    lines.append(f"{pad}- {{}}")
                    continue
                first = True
                for key, child in item.items():
                    if first:
                        first = False
                        head = f"{pad}- {key}"
                    else:
                        head = f"{' ' * (indent + 2)}{key}"
                    if isinstance(child, dict):
                        if child:
                            lines.append(f"{head}:")
                            _emit(child, indent + 4, lines)
                        else:
                            lines.append(f"{head}: {{}}")
                    elif isinstance(child, list):
                        if child:
                            lines.append(f"{head}:")
                            _emit(child, indent + 4, lines)
                        else:
                            lines.append(f"{head}: []")
                    else:
                        lines.append(f"{head}: {_scalar_text(child)}")
            elif isinstance(item, list):
                lines.append(f"{pad}-")
                _emit(item, indent + 2, lines)
            else:
                lines.append(f"{pad}- {_scalar_text(item)}")
        return
    lines.append(f"{pad}{_scalar_text(value)}")


__all__ = ["YamlDocument", "YamlError", "dumps", "load", "loads"]
