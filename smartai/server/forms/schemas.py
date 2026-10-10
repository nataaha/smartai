"""The Form Definition Language (`formEngine` 1.0) and the API's request/response models.

A form definition is one declarative document with separate concerns:

* `data.schema` — JSON Schema (2020-12): what is stored and what is valid;
* `ui`          — how a person fills it in: components, grid, steps, tables;
* `rules`       — visibility, validation and calculation, in the expression
                  language of `expressions.py`;
* `workflow`    — a state machine, with an authorization on each transition.

JSON keys are camelCase (`visibleWhen`, `colSpan`); `GET /forms/spec` serves the
JSON Schema of this model, which is the contract the React renderer is built on.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal, Optional, Union

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    WithJsonSchema,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

from smartai.server.forms.constants import (
    DEFAULT_STATES,
    FORM_ENGINE_VERSION,
    FORM_KEY_PATTERN,
    RESERVED_FORM_KEYS,
    SUBMIT_ACTION,
)
from smartai.server.forms.expressions import ExpressionError, check, dependencies, topological_order

Expression = Any


class DSLModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="allow")


class StrictDSLModel(DSLModel):
    """For the parts where an unknown key is almost certainly a typo."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


# ── data sources ──────────────────────────────────────────────────────────────


class Option(DSLModel):
    value: Any
    label: Optional[str] = None


class DataSource(StrictDSLModel):
    """Where a field's options come from: inline, an API, a named `dataSources`
    entry, or a connection.

    A `connection` source queries `GET /connections/{connection}/lookup` as the
    user types — `live` (the source itself), `cache` (the connection's metadata
    in ClickHouse) or `index` (Typesense) — and the server checks a saved value
    is one the connection knows.
    """

    type: Literal["static", "api", "ref", "connection"] = "static"
    options: Optional[list[Option]] = None
    url: Optional[str] = None
    ref: Optional[str] = None
    value_key: str = "value"
    label_key: str = "label"
    #: connection: its id, what to look up in it (DHIS2: `organisationUnits`, ...;
    #: HTTP: the connection's resource; empty: its first) and how.
    connection: Optional[str] = None
    resource: Optional[str] = None
    mode: Literal["live", "cache", "index"] = "cache"
    #: connection: characters typed before searching, and options shown.
    min_chars: int = Field(default=2, ge=0, le=20)
    limit: int = Field(default=20, ge=1, le=100)
    #: connection: a field whose value is the parent id options are filtered on
    #: (facilities of the chosen district).
    parent_field: Optional[str] = None
    #: connection: check on save that the value is one the connection knows.
    verify: bool = True
    #: connection: the error shown when it is not.
    message: Optional[str] = None

    @model_validator(mode="after")
    def _complete(self) -> "DataSource":
        if self.type == "api" and not self.url:
            raise ValueError('an "api" data source needs a url')
        if self.type == "ref" and not self.ref:
            raise ValueError('a "ref" data source needs the name of a dataSources entry')
        if self.type == "connection" and not self.connection:
            raise ValueError('a "connection" data source needs the id of a connection')
        return self


# ── UI ────────────────────────────────────────────────────────────────────────


class ColSpan(StrictDSLModel):
    """Columns (out of `layout.columns`) a field takes from each breakpoint up."""

    xs: int = Field(default=12, ge=1)
    sm: Optional[int] = Field(default=None, ge=1)
    md: Optional[int] = Field(default=None, ge=1)
    lg: Optional[int] = Field(default=None, ge=1)


class Behavior(StrictDSLModel):
    """How a field gets a value from other fields.

    * `calculated` — always the expression's value; the user cannot edit it.
    * `default`    — filled in while the field is empty; the user's value wins.
    * `suggested`  — never filled in; the UI shows the value as a suggestion.
    """

    mode: Literal["calculated", "default", "suggested"] = "calculated"
    expression: Expression


class ArrayConfig(DSLModel):
    item_schema: Optional[dict[str, Any]] = None


class TableColumn(StrictDSLModel):
    """A column of a table: a field of one row."""

    name: str
    component: str = "text"
    label: Optional[str] = None
    placeholder: Optional[str] = None
    props: dict[str, Any] = Field(default_factory=dict)
    options: Optional[list[Option]] = None
    data_source: Optional[DataSource] = None
    read_only: bool = False


class UIField(StrictDSLModel):
    name: str
    #: Key in the renderer's component registry: text, textarea, number, date,
    #: select, radio, multiselect, checkbox, image, file (images and PDFs), table
    #: — or any custom component name.
    component: str = "text"
    label: Optional[str] = None
    description: Optional[str] = None
    placeholder: Optional[str] = None
    col_span: Union[int, ColSpan, None] = None
    props: dict[str, Any] = Field(default_factory=dict)
    options: Optional[list[Option]] = None
    data_source: Optional[DataSource] = None
    visible_when: Optional[Expression] = None
    read_only: bool = False
    behavior: Optional[Behavior] = None
    #: A remote validator: the value (typed in freely) must be one this
    #: connection source knows — a national id, a facility code.
    lookup: Optional[DataSource] = None
    #: Tables: the row shape, and the columns to show (default: every row property).
    array: Optional[ArrayConfig] = None
    columns: Optional[list[TableColumn]] = None
    #: Table flags in the design's spelling (`editable`, `addable`, ...); merged into `props`.
    ui: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _merge_ui_flags(self) -> "UIField":
        if self.ui:
            self.props = {**self.ui, **self.props}
            self.ui = None
        return self


class UISection(StrictDSLModel):
    """A step of a stepper, or a tab."""

    id: str
    title: Optional[str] = Field(default=None, validation_alias=AliasChoices("title", "label"))
    description: Optional[str] = None
    #: Field names. Inline field objects are accepted and moved to `ui.fields`.
    fields: list[Union[str, UIField]] = Field(default_factory=list)
    #: `review` renders a read-only summary of the whole form instead of fields;
    #: `subform` the records of the sub-form link named by `subform`.
    component: Optional[str] = None
    subform: Optional[str] = None


class LayoutChild(StrictDSLModel):
    field: str
    col_span: Union[int, ColSpan, None] = None


class UILayout(StrictDSLModel):
    type: Literal["grid", "stepper", "tabs"] = "grid"
    columns: int = Field(default=12, ge=1, le=24)
    gap: int = Field(default=4, ge=0)
    children: Optional[list[LayoutChild]] = None


class UISchema(DSLModel):
    layout: UILayout = Field(default_factory=UILayout)
    fields: list[UIField] = Field(default_factory=list)
    steps: list[UISection] = Field(default_factory=list)
    submit_label: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _layout_shorthand(cls, data: Any) -> Any:
        """Accept `"layout": "stepper"` and `"component": "stepper"`."""
        if isinstance(data, dict):
            layout = data.get("layout", data.get("component"))
            if isinstance(layout, str):
                data = {k: v for k, v in data.items() if k != "component"}
                data["layout"] = {"type": layout}
        return data


# ── sub-forms ─────────────────────────────────────────────────────────────────


class SubformLink(StrictDSLModel):
    """Records of another form that belong to an instance of this one — e.g. the lab
    requests of a patient profile. Each record is an instance of `form` in its own
    right (own workflow and permissions) whose `parentId` is this instance."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    #: The key of the child form.
    form: str = Field(pattern=FORM_KEY_PATTERN)
    label: Optional[str] = None
    description: Optional[str] = None
    #: Fields of the child form shown in the list of records.
    columns: list[str] = Field(default_factory=list)
    #: Records needed before this instance can leave an editable state.
    min_items: Optional[int] = Field(default=None, ge=0)
    max_items: Optional[int] = Field(default=None, ge=1)


# ── rules ─────────────────────────────────────────────────────────────────────


class Rule(StrictDSLModel):
    """One rule for one target field.

    * `visibility`  — the target is shown only while `when` holds.
    * `validation`  — while `when` holds (always, if absent), `rule` must pass:
                      `{"required": true}` or an expression that must be true.
    * `calculation` — the target takes the value of `expression` (see `mode`).
    """

    id: str
    type: Literal["visibility", "validation", "calculation"]
    target: str
    when: Optional[Expression] = None
    expression: Optional[Expression] = None
    rule: Optional[Expression] = None
    mode: Literal["calculated", "default", "suggested"] = "calculated"
    message: Optional[str] = None
    priority: int = 0
    enabled: bool = True

    @model_validator(mode="after")
    def _complete(self) -> "Rule":
        if self.type == "visibility" and self.when is None:
            raise ValueError(f'rule {self.id}: a visibility rule needs "when"')
        if self.type == "calculation" and self.expression is None:
            raise ValueError(f'rule {self.id}: a calculation rule needs "expression"')
        if self.type == "validation" and self.rule is None and self.expression is None:
            raise ValueError(f'rule {self.id}: a validation rule needs "rule"')
        return self


# ── workflow & permissions ────────────────────────────────────────────────────


# `any`/`all` nest Authorization inside itself. The generated JSON Schema must not
# be recursive — fastapi-mcp inlines every $ref of the OpenAPI document and would
# never finish — so these two are described as plain objects there. `definition_schema()`
# puts the self-reference back for `GET /forms/spec`.
NestedAuthorizations = Annotated[
    Optional[list["Authorization"]],
    WithJsonSchema(
        {
            "anyOf": [{"type": "array", "items": {"type": "object"}}, {"type": "null"}],
            "default": None,
            "description": "Nested authorizations.",
        }
    ),
]


class Authorization(StrictDSLModel):
    """Who may do something. Every condition given on one node must hold; use
    `any` / `all` to combine nodes. No condition at all allows everyone signed in."""

    any: NestedAuthorizations = None
    all: NestedAuthorizations = None
    role: Optional[str] = None
    group: Optional[str] = None
    user: Optional[str] = None
    roles: Optional[list[str]] = None
    groups: Optional[list[str]] = None
    users: Optional[list[str]] = None
    #: The person who created the instance.
    owner: Optional[bool] = None
    #: A condition on the instance's data, e.g. `{"field": "amount", "lt": 1000000}`.
    expression: Optional[Expression] = None


class Transition(StrictDSLModel):
    from_: Union[str, list[str]] = Field(alias="from")
    to: str
    action: str
    label: Optional[str] = None
    #: Default: the owner for a transition out of an editable state, otherwise admins only.
    authorization: Optional[Authorization] = Field(
        default=None, validation_alias=AliasChoices("authorization", "allowed")
    )
    #: A condition on the data that must hold for the transition to be offered.
    when: Optional[Expression] = None
    require_comment: bool = False
    assign_to: Optional[str] = None

    @property
    def sources(self) -> list[str]:
        return [self.from_] if isinstance(self.from_, str) else list(self.from_)


def _default_transitions() -> list[Transition]:
    return [Transition(from_=DEFAULT_STATES[0], to=DEFAULT_STATES[1], action=SUBMIT_ACTION, label="Submit")]


class Workflow(DSLModel):
    enabled: bool = True
    states: list[str] = Field(default_factory=lambda: list(DEFAULT_STATES))
    initial: str = DEFAULT_STATES[0]
    #: States in which the data can still be changed. Default: the initial state.
    editable_states: Optional[list[str]] = None
    transitions: list[Transition] = Field(default_factory=_default_transitions)

    @model_validator(mode="before")
    @classmethod
    def _empty_means_default(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = {k: v for k, v in data.items() if not (k in ("states", "transitions") and not v)}
            if isinstance(data.get("states"), dict):
                data["states"] = list(data["states"])
        return data

    @model_validator(mode="after")
    def _consistent(self) -> "Workflow":
        if self.editable_states is None:
            self.editable_states = [self.initial]
        problems = []
        if self.initial not in self.states:
            problems.append(f'initial state "{self.initial}" is not one of the states')
        seen: set[tuple[str, str]] = set()
        for transition in self.transitions:
            for state in (*transition.sources, transition.to):
                if state not in self.states:
                    problems.append(f'transition "{transition.action}" uses unknown state "{state}"')
            for source in transition.sources:
                if (source, transition.action) in seen:
                    problems.append(f'more than one "{transition.action}" transition from "{source}"')
                seen.add((source, transition.action))
        problems += [f'editable state "{s}" is not one of the states' for s in self.editable_states if s not in self.states]
        if problems:
            raise ValueError("; ".join(problems))
        return self


class Permissions(DSLModel):
    #: Default: the owner, anyone named in a transition's authorization, and admins.
    view: Optional[Authorization] = None
    #: Default: everyone signed in.
    create: Optional[Authorization] = None
    #: Default: the owner (while the instance is in an editable state).
    edit: Optional[Authorization] = None
    #: Authorization per transition action, for transitions that carry none inline.
    transitions: dict[str, Authorization] = Field(default_factory=dict)


# ── the definition ────────────────────────────────────────────────────────────


class FormStatus(str, Enum):
    draft = "draft"
    published = "published"
    archived = "archived"


class FormMetadata(DSLModel):
    name: str
    description: Optional[str] = None
    category: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class DataSection(DSLModel):
    json_schema: dict[str, Any] = Field(alias="schema")

    @field_validator("json_schema")
    @classmethod
    def _valid_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            Draft202012Validator.check_schema(value)
        except SchemaError as exc:
            raise ValueError(f"data.schema is not a valid JSON Schema: {exc.message}") from exc
        if value.get("type", "object") != "object":
            raise ValueError('data.schema must describe an object ("type": "object")')
        return value

    @property
    def properties(self) -> dict[str, Any]:
        return self.json_schema.get("properties") or {}


_COMPONENT_BY_FORMAT = {"date": "date", "date-time": "datetime"}
_COMPONENT_BY_TYPE = {"number": "number", "integer": "number", "boolean": "checkbox", "array": "table"}


def _field_from_property(name: str, prop: dict[str, Any]) -> UIField:
    if "enum" in prop:
        return UIField(name=name, component="select", options=[Option(value=v) for v in prop["enum"]])
    component = _COMPONENT_BY_FORMAT.get(prop.get("format", "")) or _COMPONENT_BY_TYPE.get(
        prop.get("type", ""), "text"
    )
    return UIField(name=name, component=component)


class FormDefinitionSpec(DSLModel):
    id: str = Field(pattern=FORM_KEY_PATTERN)
    #: Assigned by the server; the value sent by a client is ignored.
    version: int = 1
    status: FormStatus = FormStatus.draft
    form_engine: str = FORM_ENGINE_VERSION
    metadata: FormMetadata
    data: DataSection
    ui: UISchema = Field(default_factory=UISchema)
    rules: list[Rule] = Field(default_factory=list)
    workflow: Workflow = Field(default_factory=Workflow)
    permissions: Permissions = Field(default_factory=Permissions)
    data_sources: dict[str, DataSource] = Field(default_factory=dict)
    subforms: list[SubformLink] = Field(default_factory=list)
    #: `False`: only ever filled in as a sub-form record of another form's instance.
    standalone: bool = True

    @model_validator(mode="before")
    @classmethod
    def _flat_shape(cls, data: Any) -> Any:
        """Accept the minimal `{id, name, schema}` document and empty placeholders."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if "schema" in data and "data" not in data:
            data["data"] = {"schema": data.pop("schema")}
        metadata = data.get("metadata") or {}
        if isinstance(metadata, dict) and not metadata.get("name"):
            data["metadata"] = {**metadata, "name": data.pop("name", None) or data.get("id")}
        if not data.get("permissions"):
            data.pop("permissions", None)
        if isinstance(data.get("rules"), dict):
            # {"visibility": [...], "calculation": [...]} -> one list
            data["rules"] = [
                {"type": kind, **rule} for kind, rules in data["rules"].items() for rule in rules or []
            ]
        return data

    @model_validator(mode="after")
    def _normalise_and_check(self) -> "FormDefinitionSpec":
        if self.id in RESERVED_FORM_KEYS:
            raise ValueError(f'"{self.id}" is reserved and cannot be a form id')
        if self.form_engine != FORM_ENGINE_VERSION:
            raise ValueError(f"unsupported formEngine {self.form_engine} (this server runs {FORM_ENGINE_VERSION})")
        self._normalise_ui()
        problems = [*self._check_fields(), *self._check_subforms(), *self._check_rules(), *self._check_workflow()]
        if problems:
            raise ValueError("; ".join(problems))
        return self

    # -- UI ---------------------------------------------------------------------

    def _normalise_ui(self) -> None:
        ui = self.ui
        fields = {field.name: field for field in ui.fields}
        if len(fields) != len(ui.fields):
            raise ValueError("ui.fields names a field more than once")
        for step in ui.steps:
            names: list[str] = []
            for entry in step.fields:
                if isinstance(entry, UIField):
                    if entry.name in fields:
                        raise ValueError(f'field "{entry.name}" is defined more than once')
                    fields[entry.name] = entry
                    entry = entry.name
                names.append(entry)
            step.fields = names  # type: ignore[assignment]
        referenced = [name for step in ui.steps for name in step.fields]
        properties = self.data.properties
        if not fields and not referenced:
            fields = {name: _field_from_property(name, prop) for name, prop in properties.items()}
        for name in referenced:
            if name not in fields and name.split(".")[0] in properties:
                fields[name] = _field_from_property(name, properties.get(name, {}))
        for name, field in fields.items():
            # No component given: pick the one that suits the property's type.
            if "component" not in field.model_fields_set and name in properties:
                field.component = _field_from_property(name, properties[name]).component
        for child in ui.layout.children or []:
            if child.field in fields and child.col_span is not None:
                fields[child.field].col_span = child.col_span
        ui.layout.children = None
        ui.fields = list(fields.values())

    def field(self, name: str) -> Optional[UIField]:
        return next((field for field in self.ui.fields if field.name == name), None)

    def _check_fields(self) -> list[str]:
        problems: list[str] = []
        properties = self.data.properties
        names = {field.name for field in self.ui.fields}
        for field in self.ui.fields:
            if field.name.split(".")[0] not in properties:
                problems.append(f'ui field "{field.name}" is not a property of data.schema')
            source = field.data_source
            if source and source.type == "ref" and source.ref not in self.data_sources:
                problems.append(f'field "{field.name}" refers to unknown data source "{source.ref}"')
        stepped = self.ui.layout.type in ("stepper", "tabs")
        if stepped and not self.ui.steps:
            problems.append(f'a "{self.ui.layout.type}" layout needs ui.steps')
        placed: set[str] = set()
        links = {link.id for link in self.subforms}
        for step in self.ui.steps:
            if step.component == "subform" and step.subform not in links:
                problems.append(f'step "{step.id}" shows unknown sub-form "{step.subform}"')
            for name in step.fields:
                if name not in names:
                    problems.append(f'step "{step.id}" lists unknown field "{name}"')
                placed.add(name)  # type: ignore[arg-type]
        if stepped:
            problems += [f'field "{name}" is not in any step' for name in sorted(names - placed)]
        return problems

    def _check_subforms(self) -> list[str]:
        problems: list[str] = []
        ids = [link.id for link in self.subforms]
        problems += [f'sub-form id "{i}" is used more than once' for i in sorted({i for i in ids if ids.count(i) > 1})]
        for link in self.subforms:
            if link.form == self.id:
                problems.append(f'sub-form "{link.id}" cannot be the form itself')
            if link.min_items is not None and link.max_items is not None and link.min_items > link.max_items:
                problems.append(f'sub-form "{link.id}": minItems is more than maxItems')
        for field in self.ui.fields:
            columns = [field, *(field.columns or [])]
            for item in columns:
                if item.component == "reference" and not isinstance(item.props.get("form"), str):
                    problems.append(f'"{item.name}" links to a record but names no form (props.form)')
        return problems

    def subform(self, link_id: str) -> Optional[SubformLink]:
        return next((link for link in self.subforms if link.id == link_id), None)

    # -- rules ------------------------------------------------------------------

    def compiled_rules(self) -> list[Rule]:
        """Every enabled rule: the `rules` list plus the ones written on fields
        (`visibleWhen`, `behavior`), highest priority first."""
        rules = [rule for rule in self.rules if rule.enabled]
        for field in self.ui.fields:
            if field.visible_when is not None:
                rules.append(
                    Rule(id=f"field:{field.name}:visibility", type="visibility", target=field.name, when=field.visible_when)
                )
            if field.behavior is not None:
                rules.append(
                    Rule(
                        id=f"field:{field.name}:behavior",
                        type="calculation",
                        target=field.name,
                        expression=field.behavior.expression,
                        mode=field.behavior.mode,
                    )
                )
        return sorted(rules, key=lambda rule: -rule.priority)

    def calculation_order(self) -> list[Rule]:
        """The `calculated` rules, each after the ones it depends on."""
        rules = [rule for rule in self.compiled_rules() if rule.type == "calculation" and rule.mode == "calculated"]
        graph: dict[str, set[str]] = {}
        for rule in rules:
            graph.setdefault(rule.target, set()).update(dependencies(rule.expression))
        position = {target: index for index, target in enumerate(topological_order(graph))}
        return sorted(rules, key=lambda rule: position[rule.target])

    def _check_rules(self) -> list[str]:
        problems: list[str] = []
        properties = self.data.properties
        ids = [rule.id for rule in self.rules]
        problems += [f'rule id "{rule_id}" is used more than once' for rule_id in sorted({i for i in ids if ids.count(i) > 1})]
        for rule in self.compiled_rules():
            if rule.target.split(".")[0] not in properties:
                problems.append(f'rule "{rule.id}" targets "{rule.target}", which is not in data.schema')
            for expression in (rule.when, rule.expression, _rule_expression(rule.rule)):
                try:
                    check(expression)
                except ExpressionError as exc:
                    problems.append(f'rule "{rule.id}": {exc}')
        if not problems:
            try:
                self.calculation_order()
            except ExpressionError as exc:
                problems.append(str(exc))
        return problems

    # -- workflow ---------------------------------------------------------------

    def _check_workflow(self) -> list[str]:
        problems: list[str] = []
        actions = {transition.action for transition in self.workflow.transitions}
        problems += [
            f'permissions.transitions names unknown action "{action}"'
            for action in self.permissions.transitions
            if action not in actions
        ]
        authorizations = [
            *(t.authorization for t in self.workflow.transitions),
            *self.permissions.transitions.values(),
            self.permissions.view,
            self.permissions.create,
            self.permissions.edit,
        ]
        expressions = [t.when for t in self.workflow.transitions]
        pending = [a for a in authorizations if a is not None]
        while pending:
            node = pending.pop()
            expressions.append(node.expression)
            pending += [*(node.any or []), *(node.all or [])]
        for expression in expressions:
            try:
                check(expression)
            except ExpressionError as exc:
                problems.append(f"workflow: {exc}")
        return problems

    def transition_authorization(self, transition: Transition) -> Optional[Authorization]:
        return transition.authorization or self.permissions.transitions.get(transition.action)


def definition_schema() -> dict[str, Any]:
    """The Form Definition Language as a JSON Schema."""
    schema = FormDefinitionSpec.model_json_schema(by_alias=True)
    nested = {"anyOf": [{"type": "array", "items": {"$ref": "#/$defs/Authorization"}}, {"type": "null"}], "default": None}
    schema["$defs"]["Authorization"]["properties"].update({"any": nested, "all": nested})
    return schema


def _rule_expression(rule: Any) -> Any:
    """The expression part of a validation rule (`{"required": true}` has none)."""
    if isinstance(rule, dict) and "required" in rule:
        return None
    return rule


# ── API models ────────────────────────────────────────────────────────────────


class UserContext(DSLModel):
    id: str
    name: Optional[str] = None
    #: The Casdoor user name (`owner/<username>`).
    username: Optional[str] = Field(default=None, exclude=True)
    #: The Casdoor organisation (`owner`) the user belongs to.
    organization: Optional[str] = None
    roles: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    #: Effective `org:app:resource[:sub]:action` grants from Casdoor permissions
    #: (via the user, their groups and roles); a leading `!` marks a deny.
    #: Server-side only: clients read them from `GET /auth/me/access`.
    grants: list[str] = Field(default_factory=list, exclude=True)
    is_admin: bool = False
    #: May author and publish forms for their organisation (role or permission in Casdoor).
    is_designer: bool = False


class Capabilities(DSLModel):
    """What the caller may do with the form engine as a whole — drives the UI's navigation."""

    design: bool = False
    #: Administrator of every organisation (an admin of a global Casdoor organisation).
    manage_all_organizations: bool = False


class Me(DSLModel):
    user: UserContext
    capabilities: Capabilities


class FormSummary(DSLModel):
    id: str
    name: str
    description: Optional[str] = None
    category: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    #: The version this summary describes, and its status.
    version: int
    status: FormStatus
    #: Latest published version, if any; new instances are created against it.
    published_version: Optional[int] = None
    updated_at: datetime
    #: Owning organisation; `None` for a form shared with every organisation.
    organization: Optional[str] = None
    #: The caller may fill it in / sees everyone's submissions / may change the definition.
    can_create: bool = False
    can_review: bool = False
    can_design: bool = False
    #: `False`: only filled in as a sub-form record of another form.
    standalone: bool = True


class FileRef(DSLModel):
    """What a form stores for an uploaded file."""

    id: uuid.UUID
    filename: str
    content_type: str
    size: int


class InstanceCreate(DSLModel):
    data: dict[str, Any] = Field(default_factory=dict)
    #: For a sub-form record: the instance it belongs to.
    parent_id: Optional[uuid.UUID] = None


class InstanceUpdate(DSLModel):
    data: dict[str, Any]


class TransitionRequest(DSLModel):
    comment: Optional[str] = None
    #: Save this data as part of the transition (only while the instance is editable).
    data: Optional[dict[str, Any]] = None


class InstanceOut(DSLModel):
    id: uuid.UUID
    form_id: str
    form_version: int
    state: str
    data: dict[str, Any]
    assigned_to: Optional[str] = None
    created_by: str
    organization: Optional[str] = None
    parent_id: Optional[uuid.UUID] = None
    parent_form_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class InboxItem(DSLModel):
    """An instance waiting for the caller: a workflow step they can take now."""

    instance: InstanceOut
    form_name: str
    category: Optional[str] = None
    available_transitions: list["AvailableTransition"] = Field(default_factory=list)


class Inbox(DSLModel):
    items: list[InboxItem]
    total: int


class InstanceList(DSLModel):
    items: list[InstanceOut]
    total: int
    limit: int
    offset: int


class FormEventOut(DSLModel):
    id: uuid.UUID
    event_type: str
    action: Optional[str] = None
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    actor: str
    comment: Optional[str] = None
    occurred_at: datetime


class AvailableTransition(DSLModel):
    action: str
    label: str
    to: str
    require_comment: bool = False


class WorkflowState(DSLModel):
    state: str
    states: list[str]
    available_transitions: list[AvailableTransition] = Field(default_factory=list)


class WorkflowStatus(WorkflowState):
    events: list[FormEventOut] = Field(default_factory=list)


class RuntimePermissions(DSLModel):
    can_view: bool = True
    can_edit: bool = False
    can_submit: bool = False
    #: Every workflow action of the form -> whether this user can run it right now.
    actions: dict[str, bool] = Field(default_factory=dict)


class RuntimeFormInfo(DSLModel):
    id: str
    version: int
    status: FormStatus
    form_engine: str
    name: str
    description: Optional[str] = None


class RuntimeContext(DSLModel):
    user: UserContext
    mode: Literal["edit", "view"]


class RuntimeForm(DSLModel):
    """Everything a client needs to render one form for one user, already resolved."""

    form: RuntimeFormInfo
    json_schema: dict[str, Any] = Field(alias="schema")
    ui: UISchema
    rules: list[Rule]
    lookups: dict[str, DataSource] = Field(default_factory=dict)
    workflow: WorkflowState
    permissions: RuntimePermissions
    context: RuntimeContext
    instance: Optional[InstanceOut] = None
    data: dict[str, Any] = Field(default_factory=dict)
    subforms: list[SubformLink] = Field(default_factory=list)
    #: The record this one belongs to, for a sub-form record (existing or `?parent_id=`).
    parent: Optional[InstanceOut] = None
    #: Name of the parent's form, for the way back.
    parent_form_name: Optional[str] = None


class FormUI(DSLModel):
    form: RuntimeFormInfo
    ui: UISchema
    lookups: dict[str, DataSource] = Field(default_factory=dict)


class FormEventMessage(BaseModel):
    """A form event as published to Kafka (`forms.events`)."""

    event_id: uuid.UUID
    event_type: str
    form_key: str
    form_version: int
    instance_id: uuid.UUID
    parent_id: Optional[uuid.UUID] = None
    action: Optional[str] = None
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    actor: str
    comment: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime
