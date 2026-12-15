"""Verifica el contrato de identidad de las Lambdas sin conectar a AWS."""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).parents[1] / "lambda" / "chat"


def load_function(filename, name, dependencies):
    tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    function.decorator_list = []
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    namespace = dict(dependencies)
    exec(compile(module, filename, "exec"), namespace)
    return namespace[name]


def test_incoming_keeps_connection_and_publishes_conecta_id():
    publish = Mock(return_value={"statusCode": 200})
    handle = load_function("incoming.py", "handle_message", {"handle_request": publish})
    body = {"action": "run", "data": {"customer_id": "7"}}
    handle("websocket-connection", body, "websocket-connection")
    assert publish.call_args.args[0] == "websocket-connection"
    assert publish.call_args.args[4] == "7"


@pytest.mark.parametrize("customer_id", [None, "", "abc", "0", 7])
def test_incoming_rejects_missing_or_invalid_customer_id(customer_id):
    publish = Mock()
    handle = load_function("incoming.py", "handle_message", {"handle_request": publish})
    with pytest.raises(ValueError):
        handle("conn", {"action": "run", "data": {"customer_id": customer_id}}, "conn")
    publish.assert_not_called()


def test_request_propagates_id_to_agentcore_and_connection_for_response():
    invoke = Mock(return_value={"content": "ok"})
    send = Mock()
    logger = Mock()
    action = SimpleNamespace(FINAL_RESPONSE=SimpleNamespace(value="final_response"))
    handle = load_function("request.py", "handle_run", {
        "invoke_agentcore": invoke, "send_to_client": send, "logger": logger,
        "ChatbotAction": action, "datetime": __import__("datetime").datetime,
        "uuid": __import__("uuid"),
    })
    handle({"connectionId": "conn", "userId": "conn", "agentcoreRuntimeArn": "runtime",
            "data": {"customer_id": "7", "text": "hola", "sessionId": "session",
                     "modelKwargs": {"userId": "999", "customer_id": "999"}}})
    payload = invoke.call_args.args[0]
    assert payload["userId"] == payload["customer_id"] == "7"
    assert payload["connectionId"] == "conn"
    assert send.call_args.args[0]["connectionId"] == "conn"
