"""The form engine's pure logic: the definition language, rules, validation, authorization."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from smartai.server.forms.schemas import Authorization, FormDefinitionSpec
from smartai.server.forms.utils import (
    apply_rules,
    authorize,
    can_edit,
    can_transition,
    sees_all_instances,
    user_context,
    validate_data,
)
from smartai.auth.userModel import User
from forms_helpers import PHOTO, SAMPLE, USERS, VALID, sample, sample_spec

ADA = USERS["ada"]


def errors_for(data, *, strict=True, spec=None, previous=None):
    spec = spec or sample_spec()
    data, hidden = apply_rules(spec, data, previous=previous, user=ADA)
    return validate_data(spec, data, hidden, previous=previous, user=ADA, strict=strict)


# ── the definition language ───────────────────────────────────────────────────


def test_inline_step_fields_are_hoisted_and_the_document_round_trips():
    spec = sample_spec()
    assert [step.fields for step in spec.ui.steps][0][:2] == ["firstName", "lastName"]
    assert spec.field("firstName").col_span.md == 6
    assert spec.field("contacts").props == {"editable": True, "addable": True, "deletable": True}
    stored = spec.model_dump(by_alias=True, mode="json")
    assert stored["ui"]["fields"][0]["colSpan"] == {"xs": 12, "sm": None, "md": 6, "lg": None}
    assert FormDefinitionSpec.model_validate(stored) == spec


def test_the_minimal_document_gets_a_ui_and_a_submit_workflow():
    spec = FormDefinitionSpec.model_validate(
        {
            "id": "visit",
            "schema": {
                "type": "object",
                "properties": {
                    "when": {"type": "string", "format": "date"},
                    "count": {"type": "integer"},
                    "kind": {"type": "string", "enum": ["a", "b"]},
                    "done": {"type": "boolean"},
                },
            },
            "workflow": {"enabled": True, "states": {}, "transitions": {}},
            "permissions": {},
        }
    )
    assert spec.metadata.name == "visit"
    assert {f.name: f.component for f in spec.ui.fields} == {
        "when": "date", "count": "number", "kind": "select", "done": "checkbox",
    }
    assert spec.workflow.states == ["draft", "submitted"]
    assert [(t.sources, t.to, t.action) for t in spec.workflow.transitions] == [(["draft"], "submitted", "submit")]
    assert spec.workflow.editable_states == ["draft"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"rules": [*SAMPLE["rules"],
                    {"id": "loop", "type": "calculation", "target": "fee", "expression": {"field": "amountDue"}}]},
         "Circular calculation dependency: amountDue → fee → amountDue"),
        ({"rules": [{"id": "r", "type": "visibility", "target": "nope", "when": {"field": "age", "eq": 1}}]},
         'targets "nope"'),
        ({"rules": [{"id": "r", "type": "visibility", "target": "age", "when": {"explode": 1}}]},
         "unknown expression"),
        ({"workflow": {"states": ["draft"], "initial": "draft",
                       "transitions": [{"from": "draft", "to": "gone", "action": "submit"}]}},
         'unknown state "gone"'),
        ({"id": "files"}, "reserved"),
        ({"formEngine": "9.0"}, "unsupported formEngine"),
        ({"data": {"schema": {"type": "object", "properties": {"a": {"type": "nonsense"}}}}, "ui": {}, "rules": []},
         "not a valid JSON Schema"),
    ],
)
def test_invalid_definitions_are_rejected(change, message):
    with pytest.raises(ValidationError, match=message):
        FormDefinitionSpec.model_validate(sample(**change))


def test_a_ui_field_must_exist_in_the_schema_and_in_a_step():
    document = sample()
    document["ui"]["steps"][0]["fields"].append({"name": "ghost", "component": "text"})
    with pytest.raises(ValidationError, match='"ghost" is not a property'):
        FormDefinitionSpec.model_validate(document)

    document = sample()
    document["ui"]["fields"] = [{"name": "sex", "component": "radio"}]
    document["ui"]["steps"][0]["fields"].pop()  # "sex" is now defined but in no step
    with pytest.raises(ValidationError, match='"sex" is not in any step'):
        FormDefinitionSpec.model_validate(document)


def test_a_typo_in_a_field_key_is_an_error_not_a_silently_ignored_key():
    document = sample()
    document["ui"]["steps"][0]["fields"][0]["visibleWhn"] = {"field": "age", "eq": 1}
    with pytest.raises(ValidationError, match="visibleWhn"):
        FormDefinitionSpec.model_validate(document)


# ── rules ─────────────────────────────────────────────────────────────────────


def test_calculated_fields_overwrite_whatever_the_client_sent():
    data, _hidden = apply_rules(sample_spec(), {**VALID, "amountDue": 1, "fullName": "Mallory"}, user=ADA)
    assert data["amountDue"] == 45000
    assert data["fullName"] == "Ada Okello"


def test_a_calculation_with_a_missing_input_leaves_the_field_empty():
    data, _hidden = apply_rules(sample_spec(), {"firstName": "Ada", "amountDue": 7}, user=ADA)
    assert "amountDue" not in data and "fullName" not in data


def test_hidden_fields_are_removed_from_the_data():
    adult = {**VALID, "hasGuardian": True, "guardianName": "Sam", "district": "Gulu"}
    data, hidden = apply_rules(sample_spec(), adult, user=ADA)
    assert hidden == {"district", "hasGuardian", "guardianName"}
    assert not hidden & data.keys()

    child = {**adult, "age": 9, "country": "UG"}
    data, hidden = apply_rules(sample_spec(), child, user=ADA)
    assert hidden == set()
    assert (data["district"], data["guardianName"]) == ("Gulu", "Sam")


def test_hiding_a_field_recomputes_what_was_calculated_from_it():
    document = sample()
    document["ui"]["steps"][3]["fields"][1]["visibleWhen"] = {"field": "age", "gte": 60}  # discount: seniors only
    spec = FormDefinitionSpec.model_validate(document)
    data, hidden = apply_rules(spec, VALID, user=ADA)
    assert "discount" in hidden and "discount" not in data
    assert data["amountDue"] == 50000


def test_default_and_suggested_modes_never_override_the_user():
    document = sample()
    document["rules"] = [
        {"id": "d", "type": "calculation", "mode": "default", "target": "discount", "expression": 100},
        {"id": "s", "type": "calculation", "mode": "suggested", "target": "fee", "expression": 999},
    ]
    spec = FormDefinitionSpec.model_validate(document)
    assert apply_rules(spec, {}, user=ADA)[0] == {"discount": 100}
    assert apply_rules(spec, {"discount": 7}, user=ADA)[0] == {"discount": 7}
    # Cleared on purpose after it had a value: the default does not come back.
    assert apply_rules(spec, {}, previous={"discount": 7}, user=ADA)[0] == {}


# ── validation ────────────────────────────────────────────────────────────────


def test_strict_validation_reports_errors_by_field():
    errors = errors_for({"firstName": "A", "age": -1, "dateOfBirth": "yesterday", "sex": "x",
                         "contacts": [{"name": "Sam", "phone": "abc"}, {"phone": "+256700000000"}]})
    assert errors["firstName"] == ["Must be at least 2 characters."]
    assert errors["age"] == ["Must be at least 0."]
    assert errors["dateOfBirth"] == ["Not a valid date."]
    assert errors["sex"] == ["Not one of the allowed values."]
    assert errors["contacts.0.phone"] == ["Not in the expected format."]
    assert errors["contacts.1.name"] == ["This field is required."]
    assert errors["lastName"] == errors["country"] == errors["photo"] == ["This field is required."]


def test_a_draft_needs_nothing_but_still_refuses_wrong_types():
    assert errors_for({}, strict=False) == {}
    assert errors_for({"firstName": "", "lastName": None}, strict=False) == {}
    assert errors_for({"age": "old", "contacts": [{}]}, strict=False) == {"age": ["Must be of type integer."]}


def test_a_complete_form_is_valid():
    assert errors_for({**VALID, "photo": PHOTO}) == {}


def test_validation_rules_apply_when_their_condition_holds():
    child = {**VALID, "photo": PHOTO, "age": 9, "hasGuardian": True}
    assert errors_for(child) == {"guardianName": ["Enter the guardian's name."]}
    assert errors_for({**child, "guardianName": "Sam"}) == {}
    assert errors_for({**child, "hasGuardian": False}) == {}
    assert errors_for({**VALID, "photo": PHOTO, "discount": 60000}) == {
        "discount": ["The discount cannot be more than the fee."]
    }


def test_a_hidden_required_field_is_not_required():
    document = sample()
    document["data"]["schema"]["required"].append("district")  # shown only for country == UG
    spec = FormDefinitionSpec.model_validate(document)
    assert errors_for({**VALID, "photo": PHOTO}, spec=spec) == {}
    assert errors_for({**VALID, "photo": PHOTO, "country": "UG"}, spec=spec) == {
        "district": ["This field is required."]
    }


def test_a_rule_can_compare_with_the_previously_saved_value():
    document = sample()
    document["rules"].append(
        {"id": "no-shrinking", "type": "validation", "target": "age",
         "when": {"field": "age", "source": "previous", "empty": False},
         "rule": {"operator": "gte", "left": {"field": "age"}, "right": {"field": "age", "source": "previous"}},
         "message": "Age cannot go down."}
    )
    spec = FormDefinitionSpec.model_validate(document)
    data = {**VALID, "photo": PHOTO}
    assert errors_for(data, spec=spec) == {}
    assert errors_for(data, spec=spec, previous={"age": 40}) == {"age": ["Age cannot go down."]}


# ── authorization ─────────────────────────────────────────────────────────────


def test_authorization_combines_roles_groups_owner_and_data():
    rule = Authorization.model_validate(
        {"all": [{"any": [{"role": "supervisor"}, {"groups": ["district-managers"]}]},
                 {"expression": {"field": "fee", "lt": 1000000}}]}
    )
    assert authorize(rule, USERS["sup"], data={"fee": 5})
    assert authorize(rule, USERS["dm"], data={"fee": 5})
    assert not authorize(rule, USERS["sup"], data={"fee": 2000000})
    assert not authorize(rule, ADA, data={"fee": 5})
    assert authorize(rule, USERS["sup"], data={}, ignore_data=True)

    owner = Authorization(owner=True)
    assert authorize(owner, ADA, owner_id="ada") and not authorize(owner, USERS["ben"], owner_id="ada")
    assert authorize(None, ADA)


def test_transitions_are_open_to_the_right_people_in_the_right_state():
    spec = sample_spec()
    by_action = {t.action: t for t in spec.workflow.transitions}

    def can(action, user, state, owner="ada"):
        return can_transition(spec, by_action[action], USERS[user], state=state, owner_id=owner, data={})

    # No authorization on "submit": the owner of a draft, nobody else.
    assert can("submit", "ada", "draft") and not can("submit", "ben", "draft")
    assert not can("submit", "ada", "submitted")
    assert can("approve", "sup", "review") and can("approve", "dm", "review")
    assert not can("approve", "ada", "review") and not can("approve", "sup", "submitted")
    assert can("reopen", "ada", "rejected") and not can("reopen", "sup", "rejected")
    assert can("approve", "admin", "review")


def test_a_transition_without_authorization_outside_editable_states_is_admin_only():
    document = sample()
    del document["workflow"]["transitions"][2]["authorization"]  # approve
    spec = FormDefinitionSpec.model_validate(document)
    approve = spec.workflow.transitions[2]
    assert not can_transition(spec, approve, USERS["sup"], state="review", owner_id="ada", data={})
    assert not can_transition(spec, approve, ADA, state="review", owner_id="ada", data={})
    assert can_transition(spec, approve, USERS["admin"], state="review", owner_id="ada", data={})


def test_editing_is_for_the_owner_while_the_instance_is_editable():
    spec = sample_spec()
    assert can_edit(spec, ADA, state="draft", owner_id="ada", data={})
    assert not can_edit(spec, USERS["ben"], state="draft", owner_id="ada", data={})
    assert not can_edit(spec, ADA, state="submitted", owner_id="ada", data={})
    assert not can_edit(spec, USERS["admin"], state="approved", owner_id="ada", data={})


def test_reviewers_see_every_instance_and_others_only_their_own():
    spec = sample_spec()
    assert sees_all_instances(spec, USERS["sup"]) and sees_all_instances(spec, USERS["admin"])
    assert not sees_all_instances(spec, ADA)  # {"owner": true} on "reopen" is not a reviewer role


def test_user_context_reads_casdoor_and_mobile_claims():
    casdoor = user_context(User(id="u1", name="ada", displayName="Ada", owner="moh", roles=[{"name": "supervisor"}],
                                groups=["moh/district-managers"], isAdmin=False))
    assert (casdoor.id, casdoor.name, casdoor.organization, casdoor.roles, casdoor.groups, casdoor.is_admin) == (
        "u1", "Ada", "moh", ["supervisor"], ["moh/district-managers", "district-managers"], False)
    assert not casdoor.is_designer
    mobile = user_context(User(sub="u2", roles=["admin"], organization="moh"))
    assert mobile.id == "u2" and mobile.is_admin and mobile.is_designer and mobile.organization == "moh"
    by_role = user_context(User(sub="u3", roles=[{"name": "Form-Designer"}]))
    by_permission = user_context(User(sub="u4", permissions=[{"name": "forms:design"}]))
    assert by_role.is_designer and by_permission.is_designer and not by_role.is_admin
    assert SAMPLE == copy.deepcopy(SAMPLE)
