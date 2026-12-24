"""This SDK against the API's own definition of a session.

``schema/realtime-session.schema.json`` is a copy of the JSON Schema the API
is built from, and the API's repository checks that the copy is still
identical to it. These tests hold the SDK to the copy: every public field is
typed, nothing internal is offered, and the enums, ranges and defaults the
types and the README state are the API's own.
"""
from __future__ import annotations

import inspect
import json
import re
import unittest
from pathlib import Path
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

import accelvoice
from accelvoice import events, types
from accelvoice.realtime import RealtimeConnection

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schema" / "realtime-session.schema.json").read_text())
DEFS: dict[str, Any] = SCHEMA["$defs"]
README = (ROOT / "README.md").read_text()

# Each object the schema defines, and the type that spells it out here.
TYPED = {
    "session": types.RealtimeSessionConfig,
    "audio": types.RealtimeAudioConfig,
    "input": types.RealtimeAudioInputConfig,
    "format": types.AudioFormatConfig,
    "transcription": types.TranscriptionConfig,
    "server_vad": types.ServerVADConfig,
    "semantic_vad": types.SemanticVADConfig,
    "decisions": types.DecisionsConfig,
    "question": types.DecisionQuestion,
    "option": types.DecisionOption,
    "message": types.ContextMessage,
}


def resolved(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = DEFS[node["$ref"].rsplit("/", 1)[1]]
    return node


def public(definition: str) -> dict[str, dict[str, Any]]:
    return {name: resolved(node) for name, node in DEFS[definition]["properties"].items()
            if not node.get("x-internal")}


def literals(annotation: Any) -> set[Any]:
    """The values a Literal allows, through an Optional around it."""
    if get_origin(annotation) is Literal:
        return set(get_args(annotation))
    if get_origin(annotation) in (Union, type(int | None)):
        found: set[Any] = set()
        for arg in get_args(annotation):
            found |= literals(arg)
        return found
    return set()


def spelled(value: Any) -> str:
    if isinstance(value, bool):
        return "false" if value is False else "true"
    return str(value)


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def readme_row(field: str) -> str:
    """The README's limits-table row for a field, found by its dotted name."""
    rows = [line for line in README.splitlines()
            if line.startswith("| `") and re.match(rf"\| `[a-z_.]*\b{field}`", line)]
    if len(rows) != 1:
        raise AssertionError(f"expected one README limits row for {field}, found {len(rows)}")
    return rows[0]


class SchemaTest(unittest.TestCase):
    def test_every_public_field_is_typed_and_no_internal_one_is(self):
        for definition, typed in TYPED.items():
            with self.subTest(definition=definition):
                self.assertEqual(set(get_type_hints(typed)), set(public(definition)))
                self.assertEqual(set(typed.__required_keys__), set(DEFS[definition].get("required", [])))

    def test_the_values_a_field_takes_are_the_api_s(self):
        """An enum or a constant is a Literal here, or listed in the docs where the type is a plain str."""
        for definition, typed in TYPED.items():
            hints = get_type_hints(typed)
            for field, node in public(definition).items():
                allowed = node.get("enum") or ([node["const"]] if "const" in node else None)
                if allowed is None:
                    continue
                with self.subTest(field=f"{definition}.{field}"):
                    if literals(hints[field]):
                        self.assertEqual(literals(hints[field]), set(allowed))
                    else:
                        doc = typed.__doc__ or ""
                        for value in allowed:
                            self.assertRegex(doc, rf"``\"?{re.escape(value)}\"?``")

    def test_ranges_and_defaults_are_the_ones_documented(self):
        """In the type that owns the field, and in the README's table of limits."""
        for definition, typed in TYPED.items():
            doc = flat(typed.__doc__ or "")
            for field, node in public(definition).items():
                if "minimum" not in node:
                    continue
                said = [f"{spelled(node['minimum'])} to {spelled(node['maximum'])}"]
                if "default" in node:
                    said.append(f"{spelled(node['default'])} by default")
                if "multipleOf" in node:
                    said.append(f"in steps of {node['multipleOf']}")
                with self.subTest(field=f"{definition}.{field}"):
                    row = readme_row(field)
                    for phrase in said:
                        self.assertIn(phrase, doc)
                        self.assertIn(phrase, row)
        reset = DEFS["decisions"]["properties"]["reset_each_turn"]["default"]
        self.assertIn(f"{spelled(reset)} by default", readme_row("reset_each_turn"))
        self.assertIn(f"{spelled(reset)} by default", flat(types.DecisionsConfig.__doc__ or ""))

    def test_the_counts_are_the_ones_documented(self):
        questions = DEFS["decisions"]["properties"]["questions"]
        messages = DEFS["decisions"]["properties"]["messages"]
        options = DEFS["question"]["properties"]["options"]
        decisions_doc = flat(types.DecisionsConfig.__doc__ or "")
        self.assertIn(f"{questions['minItems']} to {questions['maxItems']} of them", decisions_doc)
        self.assertIn(f"{questions['x-max-characters']} characters", decisions_doc)
        self.assertIn(f"up to {messages['maxItems']} of them and {messages['x-max-characters']}", decisions_doc)
        self.assertIn(f"Between {options['minItems']} and {options['maxItems']}",
                      flat(types.DecisionQuestion.__doc__ or ""))
        self.assertIn(f"| Questions on a session | up to {questions['maxItems']} |", README)
        self.assertIn(f"| {questions['x-max-characters']} characters in all", README)
        self.assertIn(f"| Options on a question | {options['minItems']} to {options['maxItems']} |", README)
        self.assertIn(f"up to {messages['maxItems']}, and {messages['x-max-characters']} characters", README)

    def test_nothing_internal_is_offered(self):
        """A field or value only a superadmin may send is not in the types or the docs."""
        internal_fields = {field for definition in DEFS.values()
                           for field, node in definition.get("properties", {}).items() if node.get("x-internal")}
        internal_values = {(field, value) for definition in DEFS.values()
                           for field, node in definition.get("properties", {}).items()
                           for value in node.get("x-internal-values", [])}
        self.assertTrue(internal_fields, "the schema marks some fields internal")
        sources = {path.name: path.read_text() for path in (ROOT / "src" / "accelvoice").glob("*.py")}
        sources["README.md"] = README
        for name, text in sources.items():
            for field in internal_fields:
                self.assertFalse(field in text, f"{field} is in {name}")
        for field, value in internal_values:
            self.assertNotIn(f"or {value} ", flat(README), f"{field} {value} in the README")
            self.assertNotIn(f"{value}", readme_row(field))
            self.assertNotIn(f"or {value} ", flat(types.DecisionsConfig.__doc__ or ""))

    def test_every_server_event_is_typed_with_its_fields(self):
        by_type = {}
        for shape in get_args(events.RealtimeServerEvent):
            for tag in literals(get_type_hints(shape)["type"]):
                by_type[tag] = shape
        self.assertEqual(set(by_type), set(SCHEMA["x-server-events"]))
        for event, fields in SCHEMA["x-server-events"].items():
            with self.subTest(event=event):
                self.assertEqual(set(get_type_hints(by_type[event])), set(fields))

    def test_every_client_event_the_sdk_sends_is_one_the_api_takes(self):
        source = inspect.getsource(RealtimeConnection)
        sent = set(re.findall(r'"type": "([a-z_.]+)"', source))
        self.assertEqual(sent, set(SCHEMA["x-client-events"]))
        allowed = {field for fields in SCHEMA["x-client-events"].values() for field in fields}
        for key in re.findall(r'payload\["([a-z_]+)"\]', source):
            self.assertIn(key, allowed)

    def test_the_sample_rates_are_the_api_s(self):
        self.assertEqual(set(accelvoice.PCM_SAMPLE_RATES), set(DEFS["format"]["properties"]["rate"]["enum"]))
        self.assertEqual(accelvoice.PCM_SAMPLE_RATE, DEFS["format"]["properties"]["rate"]["default"])


if __name__ == "__main__":
    unittest.main()
