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
            "data": {"customer_id": "7", "text": "hola", "sessionId": "session", "requestId": "req-1",
                     "modelKwargs": {"userId": "999", "customer_id": "999"}}})
    payload = invoke.call_args.args[0]
    assert payload["userId"] == payload["customer_id"] == "7"
    assert payload["connectionId"] == "conn"
    assert payload["requestId"] == "req-1"
    assert send.call_args.args[0]["connectionId"] == "conn"
    assert send.call_args.args[0]["requestId"] == "req-1"


def test_request_propagates_id_when_agent_fails():
    invoke = Mock(side_effect=RuntimeError("fallo"))
    send = Mock()
    handle = load_function("request.py", "handle_run", {
        "invoke_agentcore": invoke, "send_to_client": send, "logger": Mock(),
        "ChatbotAction": SimpleNamespace(FINAL_RESPONSE=SimpleNamespace(value="final_response")),
        "datetime": __import__("datetime").datetime, "uuid": __import__("uuid"),
    })
    handle({"connectionId": "conn", "agentcoreRuntimeArn": "runtime",
            "data": {"customer_id": "7", "text": "hola", "sessionId": "session", "requestId": "req-2"}})
    frame = send.call_args.args[0]
    assert frame["action"] == "error"
    assert frame["requestId"] == "req-2"


def test_failed_sqs_record_propagates_request_id():
    import json
    detail = {"connectionId": "conn", "userId": "7", "data": {"sessionId": "s", "requestId": "req-3"}}
    record = SimpleNamespace(body=json.dumps({"Message": json.dumps(detail)}))
    send = Mock()
    handle = load_function("request.py", "handle_failed_records", {
        "json": json, "send_to_client": send, "datetime": __import__("datetime").datetime,
    })
    handle([("fail", RuntimeError("error"), record)])
    assert send.call_args.args[0]["requestId"] == "req-3"


def test_streamed_token_propagates_request_id():
    send = Mock()
    handle = load_function("request.py", "on_llm_new_token", {
        "send_to_client": send, "ChatbotAction": SimpleNamespace(LLM_NEW_TOKEN=SimpleNamespace(value="llm_new_token")),
        "sequence_number": 0, "datetime": __import__("datetime").datetime,
    })
    handle("conn", "7", "session", "texto", "run", "req-4")
    assert send.call_args.args[0]["requestId"] == "req-4"
