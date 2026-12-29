import json
from pathlib import Path

import pytest

from testgen.openapi import load_openapi_file, parse_openapi_document


YAML_SPEC = """
openapi: 3.0.3
info:
  title: Pet API
  version: 1.0.0
paths:
  /pets/{petId}:
    parameters:
      - name: petId
        in: path
        required: true
        schema:
          type: integer
    get:
      summary: Get a pet
      operationId: getPet
      tags: [pets]
      responses:
        "200":
          description: Pet found
          content:
            application/json:
              schema:
                $ref: "#/components/schemas/Pet"
        "404":
          description: Pet not found
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              properties:
                on:
                  type: boolean
    delete:
      summary: Delete a pet
      responses:
        "204":
          description: Pet deleted
components:
  schemas:
    Pet:
      type: object
      properties:
        id:
          type: integer
        name:
          type: string
"""


def test_parse_openapi_yaml_extracts_operations_and_success_statuses():
    operations = parse_openapi_document(YAML_SPEC).operations

    assert [operation.source_ref for operation in operations] == [
        "GET /pets/{petId}",
        "DELETE /pets/{petId}",
    ]
    assert operations[0].expected_status == 200
    assert operations[0].parameters[0]["name"] == "petId"
    assert operations[0].summary == "Get a pet"
    assert "on" in operations[0].request_body["content"]["application/json"]["schema"]["properties"]
    assert "name" in operations[0].responses["200"]["content"]["application/json"]["schema"]["properties"]
    assert operations[1].expected_status == 204


def test_parse_openapi_accepts_json_document():
    spec = json.dumps(
        {
            "openapi": "3.1.0",
            "info": {"title": "Users", "version": "1"},
            "paths": {
                "/users": {
                    "post": {
                        "operationId": "createUser",
                        "responses": {"201": {"description": "Created"}},
                    }
                }
            },
        }
    )

    operation = parse_openapi_document(spec).operations[0]

    assert operation.method == "POST"
    assert operation.path == "/users"
    assert operation.summary == "createUser"
    assert operation.expected_status == 201


def test_load_openapi_file_reads_utf8_yaml(tmp_path):
    spec_file = tmp_path / "pets.yaml"
    spec_file.write_text(YAML_SPEC, encoding="utf-8")

    assert load_openapi_file(spec_file).operations[0].path == "/pets/{petId}"


def test_petstore_example_spec_loads_all_operations():
    spec_file = (
        Path(__file__).resolve().parents[1]
        / "samples"
        / "petstore_openapi.yaml"
    )

    operations = load_openapi_file(spec_file).operations

    assert len(operations) == 4
    assert [operation.expected_status for operation in operations] == [
        200,
        201,
        200,
        204,
    ]


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("not: [valid", "Invalid OpenAPI"),
        ("[]", "mapping/object"),
        ('{"swagger":"2.0","paths":{"/x":{}}}', "OpenAPI 3.x"),
        ('{"openapi":"3.0.0","paths":{}}', "at least one path"),
        (
            '{"openapi":"3.0.0","paths":{"/x":{"get":{"responses":{"400":{"description":"Bad"}}}}}}',
            "documents a success response",
        ),
        (
            '{"openapi":"3.0.0","paths":{"/x":{"get":{"responses":{"200":{"$ref":"#/components/responses/Missing"}}}}}}',
            "unresolved local reference",
        ),
    ],
)
def test_parse_openapi_reports_invalid_spec(document, message):
    with pytest.raises(ValueError, match=message):
        parse_openapi_document(document).operations


MIXED_SPEC = """
openapi: 3.0.3
info: {title: Shop API, version: "1"}
paths:
  /items:
    get:
      responses: {"200": {description: Items}}
  /login:
    get:
      responses: {"302": {description: Redirect to the identity provider}}
  /legacy:
    get:
      responses: {default: {description: Anything}}
"""

API_CASE = json.dumps(
    {
        "test_cases": [
            {
                "title": "Endpoint returns the documented status",
                "category": "api",
                "source_ref": "ignored",
                "steps": ["Send the request", "Read the response status"],
                "expected_results": ["A response is received", "The status matches"],
            }
        ]
    }
)


def test_documented_redirect_counts_as_the_expected_status():
    operations = {item.path: item for item in parse_openapi_document(MIXED_SPEC).operations}

    assert operations["/login"].expected_status == 302


def test_operation_without_success_response_is_skipped_and_reported():
    document = parse_openapi_document(MIXED_SPEC)

    assert document.title == "Shop API"
    assert [item.path for item in document.operations] == ["/items", "/login"]
    assert document.skipped == ["GET /legacy"]


def test_a_file_that_expands_itself_endlessly_is_refused_quickly():
    levels = "\n".join(f"  l{n}: &l{n} [{', '.join([f'*l{n - 1}'] * 9)}]" for n in range(1, 10))
    bomb = f"openapi: 3.0.0\nx:\n  l0: &l0 [a, a]\n{levels}\npaths: {{/x: {{}}}}"
    with pytest.raises(ValueError, match="too large"):
        parse_openapi_document(bomb)


def test_schemas_that_refer_to_themselves_are_fine():
    spec = {
        "openapi": "3.0.0",
        "paths": {"/tree": {"get": {"responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Node"}}}}}}}},
        "components": {"schemas": {"Node": {"type": "object", "properties": {
            "children": {"type": "array", "items": {"$ref": "#/components/schemas/Node"}}}}}},
    }
    assert len(parse_openapi_document(json.dumps(spec)).operations) == 1
