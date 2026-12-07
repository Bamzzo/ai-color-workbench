"""实验室的静态边界、在线请求和离线降级回归。"""

import asyncio
import base64
import io
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from ai.deepseek import DeepSeekProvider
from ai.provider import AIConfig, AIError, load_config
from ai.shader_lab import PRESETS, SIGNATURE, generate_shader, normalize_export, offline_shader
from ai.shader_sandbox import validate_shader
from api.server import app
from tests.test_ai import FakeTransport, _chat_response


def shader(body: str) -> str:
    return SIGNATURE + " {" + body + "}"


def response(document: dict) -> httpx.Response:
    return httpx.Response(200, json=_chat_response(json.dumps(document)))


def split_reply(proposal: dict) -> str:
    metadata = {key: proposal[key] for key in ("name", "description", "uses_time", "params")}
    return "```json\n" + json.dumps(metadata, ensure_ascii=False) + "\n```\n```glsl\n" + proposal["glsl_code"] + "\n```"


class ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks, *, delay=0):
        self.chunks = chunks
        self.delay = delay
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            await asyncio.sleep(self.delay)
            yield chunk

    async def aclose(self):
        self.closed = True


class ShaderSandboxTests(unittest.TestCase):
    def test_disallowed_tokens_and_bad_signature(self):
        for bad in ("while (true) {}", "do {} while (false);", "discard;", "#version 330",
                    "gl_FragCoord.xy;", "uniform vec4 invalid;", "out vec4 invalid;"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_shader(shader(bad + " return vec3(0.0);"))
        for code in ("void main() {} " + shader(" return vec3(0.0);"),
                     shader(" return vec3(0.0);").replace("vec2 texSize", "float texSize"),
                     "float global; " + shader("return vec3(0.0);")):
            with self.subTest(code=code), self.assertRaises(ValueError):
                validate_shader(code)

    def test_rejects_cycles_and_over_budget_loops(self):
        for body in (
            "return applyCustomFx(uTex, uv, texSize, uTime, uParams);",
            "for(int k=0;k<49;k++) {} return vec3(0.0);",
            "for(int k=-48;k<=48;k+=2) {} return vec3(0.0);",
            "for(int k=0;k<4;k+=0) {} return vec3(0.0);",
            "for(int k=0;k<4;j+=1) {} return vec3(0.0);",
            "for(int i=0;i<20;i++) { for(int j=0;j<15;j++) {} } for(int k=0;k<1;k++) {} return vec3(0.0);",
            "for(int i=0;i<32;i++) { for(int j=0;j<32;j++) {} } return vec3(0.0);",
            "for(int i=0;i<3;i++) { for(int j=0;j<3;j++) { for(int k=0;k<3;k++) {} } } return vec3(0.0);",
            "for(int i=0;i<4;i++) { (i)--; } return vec3(0.0);",
            "for(int i=0;i<4;i++) { i = 0; } return vec3(0.0);",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                validate_shader(shader(body))
        helper = "vec3 cycle() { return cycle(); }"
        with self.assertRaisesRegex(ValueError, "递归"):
            validate_shader(helper + shader("return cycle();"))

    def test_bounded_positive_strides_and_exact_budget(self):
        for header in ("int i=-6; i<=6; i++", "int i=-6; i<=6; ++i",
                       "int i=-6; i<=6; i+=1", "int i=-48; i<48; i+=2"):
            with self.subTest(header=header):
                validate_shader(shader(f"for({header}) {{}} return vec3(0.0);"))
        validate_shader(shader("for(int i=0;i<20;i++) { for(int j=0;j<15;j++) {} } return vec3(0.0);"))

    def test_ignores_comments_and_rejects_long_code(self):
        validate_shader(shader("/* while #version 旧注释 */ return vec3(0.0);"))
        with self.assertRaisesRegex(ValueError, "8192"):
            validate_shader(shader("/* " + "x" * 8192 + " */ return vec3(0.0);"))

    def test_export_revalidates_and_clamps_uniforms(self):
        code = shader("return vec3(0.0);")
        custom = normalize_export(dict(glsl_code=code, params=[20000, -20000], mix=2, time=-1))
        self.assertEqual(custom["params"], [10000, -10000, 0, 0])
        self.assertEqual(custom["mix"], 1)
        self.assertEqual(custom["time"], 0)
        with self.assertRaises(ValueError):
            normalize_export(dict(glsl_code=code, params=[True], mix=1))


class ShaderApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_all_templates_load_without_using_the_online_client(self):
        with patch("api.server.load_config") as config:
            for preset in PRESETS:
                with self.subTest(preset=preset):
                    data = self.client.post("/api/ai/shader", json={"preset_id": preset}).json()["data"]
                    validate_shader(data["glsl_code"])
                    self.assertEqual(data["source"], "offline_preset")
                    self.assertGreaterEqual(len(data["params"]), 1)
            config.assert_not_called()

    def test_no_key_and_network_failure_respect_fallback_flag(self):
        with patch("api.server.load_config", return_value=AIConfig()):
            data = self.client.post("/api/ai/shader", json={"intent": "油画笔触"}).json()["data"]
            self.assertEqual(data["source"], "offline_preset")
            self.assertEqual(data["preset_id"], "kuwahara")
            for body in ({"intent": "动态雨夜玻璃"},
                         {"intent": "CRT", "allow_offline_fallback": False}):
                error = self.client.post("/api/ai/shader", json=body).json()["data"]
                self.assertEqual(error["source"], "error")
                self.assertIn("[离线模式]", error["fallback_reason"])
                self.assertNotIn("glsl_code", error)
        failure = httpx.ConnectError("test transport unavailable")
        transport = FakeTransport([failure, failure]).transport()
        with patch("api.server.load_config", return_value=AIConfig(api_key="fixture")), patch(
            "ai.shader_lab.DeepSeekProvider", side_effect=lambda config, _: DeepSeekProvider(config, transport),
        ):
            for intent in ("CRT", "动态雨夜玻璃"):
                error = self.client.post("/api/ai/shader", json={"intent": intent}).json()["data"]
                self.assertEqual(error["source"], "error")
                self.assertIn("[网络/TLS错误]", error["fallback_reason"])
                self.assertNotIn("glsl_code", error)

    def test_wrapped_json_preserves_escapes_and_multiline_source(self):
        proposal = offline_shader("", "crt")
        proposal["description"] = '保留 "引号"、换行\n和 <think>文字</think>'
        wrapped = "<think>计算参数\n</think>\n```json\n" + json.dumps(proposal, indent=2) + "\n```"
        fake = FakeTransport([httpx.Response(200, json=_chat_response(wrapped))])
        data = generate_shader(AIConfig(api_key="fixture"), "CRT", transport=fake.transport())
        self.assertEqual(data["description"], proposal["description"])
        self.assertEqual(data["glsl_code"], proposal["glsl_code"])
        self.assertEqual(len(fake.requests), 1)

    def test_validation_retry_shares_the_hard_deadline(self):
        clock = 0.0
        proposal = offline_shader("", "crt")

        async def post(*args):
            nonlocal clock
            self.assertEqual(args[1], 180 - clock)
            clock += 89
            return "{}" if clock == 89 else json.dumps(proposal)

        with patch("ai.shader_lab.time.monotonic", side_effect=lambda: clock), patch(
            "ai.shader_lab.DeepSeekProvider.post_shader", side_effect=post,
        ) as client:
            result = generate_shader(AIConfig(api_key="fixture"), "CRT")
        self.assertEqual(client.call_count, 2)
        self.assertEqual(result["validation_repairs"], 1)

    def test_direct_domains_bypass_flag_and_shader_read_timeout(self):
        host = "https://API.MINIMAX.CN/v1"
        proxy_url = "https://example.test/v1"
        with patch.dict(os.environ, {"AI_BASE_URL": proxy_url, "AI_BYPASS_PROXY": "true",
                                    "AI_DIRECT_DOMAINS": " EXAMPLE.TEST. , ", "AI_SHADER_TIMEOUT_S": "96"}, clear=True):
            config = load_config(os.devnull)
        self.assertTrue(config.bypass_proxy)
        self.assertEqual(config.direct_domains, ("example.test",))
        self.assertEqual(config.shader_timeout_seconds, 96)
        self.assertTrue(AIConfig(base_url="https://api.minimax.cn.example.test").trust_env_proxy)
        for url, bypass, trusted in ((host, False, False), (proxy_url, False, True), (proxy_url, True, False)):
            with self.subTest(url=url, bypass=bypass):
                fake = FakeTransport([response(offline_shader("", "crt"))])
                config = AIConfig(api_key="fixture", base_url=url, bypass_proxy=bypass, shader_timeout_seconds=96)
                with patch("ai.deepseek.httpx.AsyncClient", wraps=httpx.AsyncClient) as client:
                    generate_shader(config, "CRT", transport=fake.transport())
                self.assertIs(client.call_args.kwargs["trust_env"], trusted)
                self.assertEqual(client.call_args.kwargs["timeout"].read, 45)

    def test_split_reply_with_plain_glsl_and_json_metadata(self):
        proposal = offline_shader("", "glitch")
        proposal["description"] = '保留 "引号"\n和换行'
        text = "<think>内部推理</think>\n" + split_reply(proposal)
        fake = FakeTransport([httpx.Response(200, json=_chat_response(text))])
        result = generate_shader(AIConfig(api_key="fixture"), "动态 VHS", transport=fake.transport())
        self.assertEqual(result["description"], proposal["description"])
        self.assertEqual(result["glsl_code"], proposal["glsl_code"])
        self.assertTrue(result["uses_time"])

    def test_sse_aggregates_chunks_and_does_not_append_reasoning(self):
        proposal = offline_shader("", "crt")
        text = split_reply(proposal)
        events = [dict(choices=[dict(delta=dict(reasoning_content="推理内容"))])]
        events.extend(dict(choices=[dict(delta=dict(content=text[i:i + 101]))]) for i in range(0, len(text), 101))
        events += [dict(choices=[dict(delta={}, finish_reason="stop")]), dict(choices=[], usage={})]
        wire = b": keep-alive\r\n\r\n" + b"".join(
            ("data: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n").encode() for event in events
        ) + b"data: [DONE]\r\n\r\n"
        stream = ChunkStream(wire[i:i + 7] for i in range(0, len(wire), 7))
        fake = FakeTransport([httpx.Response(200, headers={"content-type": "text/event-stream; charset=utf-8"}, stream=stream)])
        result = generate_shader(AIConfig(api_key="fixture"), "CRT", transport=fake.transport())
        self.assertEqual(result["glsl_code"], proposal["glsl_code"])
        self.assertTrue(stream.closed)

    def test_continuing_stream_is_closed_at_hard_deadline(self):
        stream = ChunkStream([b": heartbeat\n\n"] * 100, delay=0.01)
        fake = FakeTransport([httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)])
        client = DeepSeekProvider(AIConfig(api_key="fixture", shader_timeout_seconds=2), fake.transport())
        with self.assertRaisesRegex(AIError, "2s 总时限") as error:
            asyncio.run(client.post_shader([], 0.05, "test", False))
        self.assertEqual(error.exception.code, "SHADER_TIMEOUT")
        self.assertTrue(stream.closed)

    def test_shader_read_timeout_reports_idle_limit(self):
        fake = FakeTransport([httpx.ReadTimeout("fixture")])
        with self.assertRaisesRegex(AIError, "45s 未收到新数据"):
            generate_shader(AIConfig(api_key="fixture"), "CRT", transport=fake.transport())

    def test_shader_overrides_and_reasoning_rejection_only_retry_once(self):
        settings = {"AI_MODEL":"color-model", "AI_SHADER_MODEL":"code-model",
                    "AI_SHADER_MAX_TOKENS":"9100", "AI_SHADER_REASONING_EFFORT":"minimal"}
        with patch.dict(os.environ, settings, clear=True):
            config = load_config(os.devnull)
        def reject():
            return httpx.Response(400, json={"error": {"message": "Unsupported field reasoning_effort"}})

        ready = response(offline_shader("", "crt"))
        for provider, budget_key in (("minimax", "max_completion_tokens"), ("deepseek", "max_tokens")):
            shader_config = replace(config, provider=provider, api_key="fixture")
            fake = FakeTransport([reject(), ready])
            result = generate_shader(shader_config, "CRT", transport=fake.transport())
            sent, retried = [json.loads(req.content) for req in fake.requests]
            self.assertEqual(result["model"], "code-model")
            self.assertEqual(config.model, "color-model")
            self.assertTrue(sent["stream"])
            self.assertEqual(sent[budget_key], 9100)
            self.assertEqual(sent["reasoning_effort"], "minimal")
            self.assertNotIn("response_format", sent)
            self.assertNotIn("reasoning_effort", retried)
            fake = FakeTransport([reject(), reject()])
            with self.assertRaisesRegex(AIError, "HTTP 400"):
                generate_shader(shader_config, "CRT", transport=fake.transport())
            self.assertEqual(len(fake.requests), 2)

    def test_reasoning_rejection_is_remembered_during_output_repair(self):
        ready = response(offline_shader("", "crt"))
        fake = FakeTransport([httpx.Response(400, text="reasoning_effort is unsupported"), response({}), ready])
        result = generate_shader(AIConfig(api_key="fixture"), "CRT", transport=fake.transport())
        sent = [json.loads(req.content) for req in fake.requests]
        self.assertEqual([payload.get("reasoning_effort") for payload in sent], ["low", None, None])
        self.assertEqual(result["validation_repairs"], 1)

    def test_default_shader_request_uses_text_and_stats_without_image(self):
        config = AIConfig(api_key="fixture", multimodal=True)
        fake = FakeTransport([response(offline_shader("", "crt"))])
        with patch("api.server.load_config", return_value=config), patch(
            "ai.shader_lab.DeepSeekProvider", side_effect=lambda cfg, _: DeepSeekProvider(cfg, fake.transport()),
        ):
            result = self.client.post("/api/ai/shader", json={
                "intent": "CRT", "image_stats": {"mean_luma": 0.5},
            }).json()["data"]
        request = json.loads(fake.requests[0].content)
        self.assertIsInstance(request["messages"][1]["content"], str)
        self.assertIn("原图统计", request["messages"][1]["content"])
        self.assertNotIn("image_url", fake.requests[0].content.decode())
        self.assertEqual(result["image_context"], "stats")

    def test_repair_request_carries_source_log_and_clamps_ai_reply(self):
        document = offline_shader("", "crt")
        document["params"][0].update(value=4, default=-1)
        fake = FakeTransport([response(document)])
        config = AIConfig(api_key="fixture")
        with patch("api.server.load_config", return_value=config), patch(
            "api.server.generate_shader", side_effect=lambda cfg, intent, **kw:
                generate_shader(cfg, intent, transport=fake.transport(), **kw),
        ):
            result = self.client.post("/api/ai/shader", json={
                "intent": "修改 CRT", "current_code": "一定要保留当时的代码",
                "compile_error": "ERROR: 1:4: expected semicolon",
            }).json()["data"]
        sent = json.loads(fake.requests[0].read())["messages"][1]["content"]
        self.assertIn("一定要保留当时的代码", sent)
        self.assertIn("ERROR: 1:4: expected semicolon", sent)
        self.assertEqual(result["params"][0]["default"], 0)
        self.assertEqual(result["params"][0]["value"], 1)

    def test_image_rejection_and_static_repair_each_retry_once(self):
        thumbnail = io.BytesIO()
        Image.new("RGB", (10, 10), "green").save(thumbnail, format="JPEG")
        image = "data:image/jpeg;base64," + base64.b64encode(thumbnail.getvalue()).decode()
        valid = offline_shader("", "crt")
        fake = FakeTransport([
            httpx.Response(415), response({**valid, "glsl_code": shader("discard;")}), response(valid),
        ])
        result = generate_shader(AIConfig(api_key="fixture", multimodal=True), "CRT",
                                 image_data_url=image, image_stats={"mean_luma": 0.5},
                                 transport=fake.transport())
        messages = [json.loads(req.read())["messages"] for req in fake.requests]
        self.assertEqual(len(messages), 3)
        self.assertEqual(messages[0][1]["content"][1]["image_url"]["url"], image)
        self.assertIsInstance(messages[1][1]["content"], str)
        self.assertIn("discard", messages[2][-1]["content"])
        self.assertEqual(result["source"], "online")
        self.assertEqual(result["validation_repairs"], 1)
