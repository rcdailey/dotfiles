"""A stand-in for the Linear GraphQL API at the CLI's HTTP boundary.

Tests subclass ``FakeLinear`` and define one ``field_<name>`` method per top-level GraphQL field
the command under test reads or writes. The fake answers each request field by field, whatever
aliases or batching the CLI uses, so tests keep passing when commands change how they combine
requests. Resolvers return whole nodes; the CLI reads only the fields it selected.

Like Linear, a resolver that raises ``FakeError`` fails the whole request, and every field of a
mutation document is recorded in ``mutations`` as ``(field, arguments)`` before it runs.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import unittest
from typing import Any
from unittest import mock

from linear_cli import _http

_NAME_RE = re.compile(r"[_A-Za-z][_0-9A-Za-z]*")
_NUMBER_RE = re.compile(r"-?\d+(\.\d+)?")


class FakeError(Exception):
    """A GraphQL error that fails the whole request, as Linear's "Entity not found" does."""


class FakeLinear:
    """Answers GraphQL requests from ``field_<name>`` resolvers and records mutations."""

    def __init__(self) -> None:
        self.requests = 0
        self.mutations: list[tuple[str, dict]] = []

    def install(self, test: unittest.TestCase) -> None:
        """Route the CLI's HTTP requests to this fake for the duration of ``test``."""
        for patcher in (
            mock.patch.object(_http, "post", self._post),
            mock.patch.dict(os.environ, {"LINEAR_API_KEY": "test-key"}),
        ):
            patcher.start()
            test.addCleanup(patcher.stop)

    def after_request(self) -> None:
        """Hook run after each request; subclasses use it to model reads that lag writes."""

    def _post(self, url: str, body: bytes, headers: dict[str, str]) -> _http.Response:
        self.requests += 1
        payload = json.loads(body)
        try:
            data = self._answer(payload["query"], payload.get("variables") or {})
            response: dict = {"data": data}
        except FakeError as exc:
            response = {"data": None, "errors": [{"message": str(exc)}]}
        self.after_request()
        return _http.Response(200, http.client.HTTPMessage(), json.dumps(response).encode())

    def _answer(self, document: str, variables: dict) -> dict:
        is_mutation = document.lstrip().startswith("mutation")
        data: dict = {}
        for alias, field, args in _Parser(document, variables).top_level_fields():
            if is_mutation:
                self.mutations.append((field, args))
            resolver = getattr(self, f"field_{field}", None)
            if resolver is None:
                raise AssertionError(f"FakeLinear has no resolver for field '{field}'")
            data[alias] = resolver(**args)
        return data


class _Parser:
    """Reads the top-level fields of one GraphQL operation and their resolved arguments."""

    def __init__(self, document: str, variables: dict) -> None:
        self.text = document
        self.variables = variables
        self.pos = document.index("{") + 1

    def top_level_fields(self) -> list[tuple[str, str, dict]]:
        fields = []
        while self._peek() != "}":
            name = self._name()
            alias = name
            if self._peek() == ":":
                self.pos += 1
                name = self._name()
            args = self._arguments() if self._peek() == "(" else {}
            while self._peek() == "@":
                self.pos += 1
                self._name()
                self._arguments()
            if self._peek() == "{":
                self._skip_block()
            fields.append((alias, name, args))
        return fields

    def _peek(self) -> str:
        while self.text[self.pos] in " \t\r\n,":
            self.pos += 1
        return self.text[self.pos]

    def _name(self) -> str:
        self._peek()
        match = _NAME_RE.match(self.text, self.pos)
        if not match:
            raise AssertionError(f"expected a name at {self.text[self.pos : self.pos + 30]!r}")
        self.pos = match.end()
        return match.group()

    def _arguments(self) -> dict:
        self.pos += 1  # (
        args = {}
        while self._peek() != ")":
            key = self._name()
            self._peek()
            self.pos += 1  # :
            args[key] = self._value()
        self.pos += 1
        return args

    def _value(self) -> Any:
        char = self._peek()
        if char == "$":
            self.pos += 1
            return self.variables.get(self._name())
        if char == "{":
            self.pos += 1
            obj = {}
            while self._peek() != "}":
                key = self._name()
                self._peek()
                self.pos += 1
                obj[key] = self._value()
            self.pos += 1
            return obj
        if char == '"':
            end = self.text.index('"', self.pos + 1)
            value = self.text[self.pos + 1 : end]
            self.pos = end + 1
            return value
        if number := _NUMBER_RE.match(self.text, self.pos):
            self.pos = number.end()
            return float(number.group()) if number.group(1) else int(number.group())
        name = self._name()
        return {"true": True, "false": False, "null": None}.get(name, name)

    def _skip_block(self) -> None:
        depth = 0
        while True:
            char = self.text[self.pos]
            self.pos += 1
            depth += {"{": 1, "}": -1}.get(char, 0)
            if depth == 0:
                return
