import runpy

import httpx

PROBE = runpy.run_path("scripts/check_gpu.py")


def test_gpu_probe_distinguishes_cuda_failure_from_other_http_failure():
    summarize = PROBE["summarize_response"]
    cuda = summarize(httpx.Response(500, json={
        "error": "CUDA error: an illegal memory access was encountered; private detail"}))
    other = summarize(httpx.Response(500, json={"error": "private service failure"}))
    assert cuda["cuda_illegal_access"] and not cuda["completed"]
    assert not other["cuda_illegal_access"] and not other["completed"]
    assert "private" not in str(cuda) + str(other)


def test_gpu_probe_does_not_equate_generation_with_valid_decision():
    result = PROBE["summarize_response"](httpx.Response(200, json={
        "done": True, "message": {"thinking": "private", "content": "unvalidated claim"}}))
    assert result["completed"]
    assert "private" not in str(result) and "unvalidated" not in str(result)
    tools = [{"function": {"name": "choose", "parameters": {
        "type": "object", "properties": {"action": {"enum": ["help"]}},
        "required": ["action"], "additionalProperties": False}}}]
    assert not PROBE["schema_valid"]([], tools)
    assert PROBE["schema_valid"]([{"function": {
        "index": 0, "name": "choose", "arguments": {"action": "help"}}}], tools)
    assert not PROBE["schema_valid"]([{"function": {
        "name": "choose", "arguments": {"action": "invented"}}}], tools)
