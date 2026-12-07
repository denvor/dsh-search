"""dsh-search CLI 的单元测试（unittest，零第三方依赖）。"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dsh_search_cli  # noqa: E402


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._tmp = tempfile.mkdtemp()
        os.chdir(self._tmp)
        self._env_keys = ["BASE_URL", "BASEURL", "API_KEY", "APIKEY", "MODEL"]
        self._saved = {k: os.environ.get(k) for k in self._env_keys}
        for k in self._env_keys:
            os.environ.pop(k, None)
        self.addCleanup(self._restore)

    def _restore(self):
        os.chdir(self._old_cwd)
        shutil.rmtree(self._tmp, ignore_errors=True)
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _write_env(self, text):
        p = os.path.join(self._tmp, ".env")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_load_config_does_not_touch_skill_env(self):
        # 隔离靠注入 search_dirs，不重命名真实 skill/.env
        skill_env = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"
        )
        before = os.path.exists(skill_env)
        with mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [self._tmp]):
            with self.assertRaises(dsh_search_cli.MissingConfigError):
                dsh_search_cli.load_config()
        self.assertEqual(os.path.exists(skill_env), before)

    def test_load_config_reads_injected_search_dirs(self):
        os.makedirs(os.path.join(self._tmp, "sub"))
        with open(os.path.join(self._tmp, "sub", ".env"), "w", encoding="utf-8") as f:
            f.write("BASE_URL=https://injected/\nAPI_KEY=sk-inj\n")
        with mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [self._tmp, os.path.join(self._tmp, "sub")]):
            cfg = dsh_search_cli.load_config()
        self.assertEqual(cfg.base_url, "https://injected/")

    def test_parse_env_file_basic(self):
        p = self._write_env('# 注释\n\nBASE_URL="https://x/"\nAPI_KEY=sk-1\n')
        d = dsh_search_cli.parse_env_file(p)
        self.assertEqual(d["BASE_URL"], "https://x/")
        self.assertEqual(d["API_KEY"], "sk-1")

    def test_load_config_alias_keys(self):
        p = self._write_env("BASEURL=https://gw/\nAPIKEY=sk-2\n")
        with mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [self._tmp]):
            cfg = dsh_search_cli.load_config(env_path=p)
        self.assertEqual(cfg.base_url, "https://gw/")
        self.assertEqual(cfg.api_key, "sk-2")
        self.assertEqual(cfg.model, "deepseek-v4-flash")

    def test_load_config_missing_keys(self):
        p = self._write_env("BASE_URL=https://gw/\n")
        with mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [self._tmp]):
            with self.assertRaises(dsh_search_cli.MissingConfigError):
                dsh_search_cli.load_config(env_path=p)

    def test_env_path_alias_beats_cwd_canonical(self):
        self._write_env("BASE_URL=https://cwd/\nAPI_KEY=cwd-key\n")
        p = os.path.join(self._tmp, "alias.env")
        with open(p, "w", encoding="utf-8") as f:
            f.write("BASEURL=https://alias/\nAPIKEY=alias-key\n")
        with mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [self._tmp]):
            cfg = dsh_search_cli.load_config(env_path=p)
        self.assertEqual(cfg.base_url, "https://alias/")
        self.assertEqual(cfg.api_key, "alias-key")


class RequestParseTest(unittest.TestCase):
    def test_send_message_builds_request(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured.update(url=url, headers=headers, body=body, timeout=timeout)
            return {"model": "deepseek-v4-flash", "content": [], "usage": {}}

        cfg = dsh_search_cli.Config("https://gw/", "sk-test-sentinel", "deepseek-v4-flash")
        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.send_message(
                cfg, "q", dsh_search_cli.SEARCH_TOOL, 300, 30.0, with_date=True
            )

        self.assertEqual(captured["url"], "https://gw/v1/messages")
        self.assertEqual(captured["headers"]["x-api-key"], "sk-test-sentinel")
        self.assertEqual(captured["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(captured["body"]["tools"], [dsh_search_cli.SEARCH_TOOL])
        self.assertEqual(captured["body"]["max_tokens"], 300)
        content = captured["body"]["messages"][0]["content"]
        self.assertEqual(captured["body"]["messages"][0]["role"], "user")
        self.assertTrue(content.startswith("今天是 "))
        self.assertTrue(content.endswith("\n\nq"))

    def test_parse_response_text_and_citations(self):
        resp = {
            "model": "m",
            "usage": {"input_tokens": 1},
            "content": [
                {"type": "thinking", "thinking": "..."},
                {"type": "server_tool_use", "name": "deepseek_web_search"},
                {
                    "type": "text",
                    "text": "答案",
                    "citations": [
                        {"type": "web_search_result_location", "title": "T", "url": "U"}
                    ],
                },
            ],
        }
        r = dsh_search_cli.parse_response(resp)
        self.assertEqual(r.answer, "答案")
        self.assertEqual(r.citations, [dsh_search_cli.Citation("T", "U")])
        self.assertEqual(r.model, "m")
        self.assertEqual(r.usage, {"input_tokens": 1})

    def test_parse_response_dedupes_citations(self):
        resp = {
            "content": [
                {
                    "type": "text",
                    "text": "a",
                    "citations": [
                        {"type": "web_search_result_location", "title": "T", "url": "U"},
                        {"type": "web_search_result_location", "title": "T", "url": "U"},
                        {"type": "web_search_result_location", "title": "T2", "url": "U2"},
                    ],
                }
            ]
        }
        self.assertEqual(
            dsh_search_cli.parse_response(resp).citations,
            [dsh_search_cli.Citation("T", "U"), dsh_search_cli.Citation("T2", "U2")],
        )

    def test_send_message_prompts_current_date_for_search(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return {"content": []}

        cfg = dsh_search_cli.Config("https://gw/", "sk", "m")
        today = datetime.date.today().isoformat()
        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.send_message(
                cfg, "今天有什么新闻", dsh_search_cli.SEARCH_TOOL, 100, 10.0, with_date=True
            )
        content = captured["body"]["messages"][0]["content"]
        self.assertIn(f"今天是 {today}", content)
        self.assertIn("今天有什么新闻", content)

    def test_send_message_without_date_flag_adds_no_prefix(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return {"content": []}

        cfg = dsh_search_cli.Config("https://gw/", "sk", "m")
        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.send_message(
                cfg, "q", dsh_search_cli.SEARCH_TOOL, 100, 10.0, with_date=False
            )
        self.assertEqual(captured["body"]["messages"][0]["content"], "q")

    def test_send_message_without_date_flag_adds_nothing(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return {"content": []}

        cfg = dsh_search_cli.Config("https://gw/", "sk", "m")
        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.send_message(cfg, "https://a/", dsh_search_cli.SEARCH_TOOL, 100, 10.0)
        self.assertEqual(captured["body"]["messages"][0]["content"], "https://a/")

    def test_parse_response_empty_answer(self):
        r = dsh_search_cli.parse_response({"content": [{"type": "thinking", "thinking": "x"}]})
        self.assertEqual(r.answer, "")

    def test_parse_response_citation_missing_fields(self):
        resp = {
            "content": [
                {
                    "type": "text",
                    "text": "a",
                    "citations": [{"type": "web_search_result_location"}],
                }
            ]
        }
        self.assertEqual(dsh_search_cli.parse_response(resp).citations, [])

    def test_http_post_non_2xx_raises_gateway_error(self):
        body = json.dumps({"error": {"message": "bad"}}).encode("utf-8")
        err = urllib.error.HTTPError(
            "https://gw/v1/messages", 400, "Bad Request", {}, io.BytesIO(body)
        )
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(dsh_search_cli.GatewayError) as cm:
                dsh_search_cli._http_post("https://gw/v1/messages", {}, {}, 30.0)
        self.assertIn("bad", cm.exception.message)
        self.assertNotIn("sk-", cm.exception.message)

    def test_http_post_non_2xx_empty_body_mentions_status(self):
        err = urllib.error.HTTPError(
            "https://gw/v1/messages", 502, "Bad Gateway", {}, io.BytesIO(b"")
        )
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(dsh_search_cli.GatewayError) as cm:
                dsh_search_cli._http_post("https://gw/v1/messages", {}, {}, 30.0)
        self.assertIn("502", cm.exception.message)

    def test_http_post_non_json_body_raises_gateway_error(self):
        resp = mock.MagicMock()
        resp.read.return_value = b"<html>gateway</html>"
        resp.__enter__ = lambda s: s
        resp.__exit__ = lambda s, *a: False
        with mock.patch("urllib.request.urlopen", return_value=resp):
            with self.assertRaises(dsh_search_cli.GatewayError):
                dsh_search_cli._http_post("https://gw/v1/messages", {}, {}, 30.0)

    def test_http_post_non_dict_json_raises_gateway_error(self):
        resp = mock.MagicMock()
        resp.read.return_value = b"[1,2,3]"
        resp.__enter__ = lambda s: s
        resp.__exit__ = lambda s, *a: False
        with mock.patch("urllib.request.urlopen", return_value=resp):
            with self.assertRaises(dsh_search_cli.GatewayError):
                dsh_search_cli._http_post("https://gw/v1/messages", {}, {}, 30.0)

    def test_http_post_url_error_raises_gateway_error(self):
        err = urllib.error.URLError("connection refused")
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(dsh_search_cli.GatewayError) as cm:
                dsh_search_cli._http_post("https://gw/v1/messages", {}, {}, 30.0)
        self.assertIn("connection refused", cm.exception.message)

    def test_http_post_timeout_raises_gateway_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(dsh_search_cli.GatewayError) as cm:
                dsh_search_cli._http_post("https://gw/v1/messages", {}, {}, 30.0)
        self.assertIn("timed out", cm.exception.message)

    def test_parse_response_keeps_unknown_citation_type(self):
        resp = {
            "content": [
                {
                    "type": "text",
                    "text": "a",
                    "citations": [
                        {"type": "web_fetch_result_location", "title": "F", "url": "FU"},
                        {"title": "NT", "url": "NU"},
                    ],
                }
            ]
        }
        self.assertEqual(
            dsh_search_cli.parse_response(resp).citations,
            [dsh_search_cli.Citation("F", "FU"), dsh_search_cli.Citation("NT", "NU")],
        )

    def test_parse_response_skips_citation_without_title_and_url(self):
        resp = {
            "content": [
                {"type": "text", "text": "a", "citations": [{"type": "x"}]}
            ]
        }
        self.assertEqual(dsh_search_cli.parse_response(resp).citations, [])


class CliTest(unittest.TestCase):
    def setUp(self):
        self._cfg = dsh_search_cli.Config("https://gw/", "sk-test-sentinel", "deepseek-v4-flash")
        self._resp = {
            "model": "m",
            "usage": {},
            "content": [{"type": "text", "text": "答案", "citations": []}],
        }
        # 本类验证 tools 模式的行为；缺省模式已是 api，这里显式固定
        self._settings_patch = mock.patch.object(
            dsh_search_cli, "load_runtime_settings",
            return_value=dsh_search_cli.RuntimeSettings("tools", None),
        )
        self._settings_patch.start()
        self.addCleanup(self._settings_patch.stop)
        # 不写真实 skill 目录的日志，保持测试隔离
        self._log_patch = mock.patch.object(
            dsh_search_cli, "load_log_settings",
            return_value=dsh_search_cli.LogSettings(False, ""),
        )
        self._log_patch.start()
        self.addCleanup(self._log_patch.stop)

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = dsh_search_cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_format_json_shape(self):
        out = json.loads(
            dsh_search_cli.format_json(
                dsh_search_cli.SearchResult(
                    "a", [dsh_search_cli.Citation("t", "u")], {"input_tokens": 1}, "m"
                )
            )
        )
        self.assertEqual(out["answer"], "a")
        self.assertEqual(out["citations"], [{"title": "t", "url": "u"}])

    def test_format_pretty_contains_answer_and_urls(self):
        s = dsh_search_cli.format_pretty(
            dsh_search_cli.SearchResult("答案", [dsh_search_cli.Citation("标题", "https://u")], {}, "m")
        )
        self.assertIn("答案", s)
        self.assertIn("https://u", s)

    def test_main_missing_config_exit2(self):
        with mock.patch.object(
            dsh_search_cli, "load_config", side_effect=dsh_search_cli.MissingConfigError("缺")
        ):
            code, out, err = self._run(["search", "q"])
        self.assertEqual(code, 2)
        self.assertNotIn("sk-", err)

    def test_main_http_error_exit3(self):
        with mock.patch.object(dsh_search_cli, "load_config", return_value=self._cfg), mock.patch.object(
            dsh_search_cli, "_http_post", side_effect=dsh_search_cli.GatewayError("boom")
        ):
            code, out, err = self._run(["search", "q"])
        self.assertEqual(code, 3)

    def test_main_empty_answer_exit3(self):
        resp = {"content": [{"type": "thinking", "thinking": "x"}]}
        with mock.patch.object(dsh_search_cli, "load_config", return_value=self._cfg), mock.patch.object(
            dsh_search_cli, "_http_post", return_value=resp
        ):
            code, out, err = self._run(["search", "q"])
        self.assertEqual(code, 3)

    def test_main_search_uses_search_tool(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return self._resp

        with mock.patch.object(dsh_search_cli, "load_config", return_value=self._cfg), mock.patch.object(
            dsh_search_cli, "_http_post", fake
        ):
            code, out, err = self._run(["search", "q"])
        self.assertEqual(code, 0)
        self.assertEqual(captured["body"]["tools"], [dsh_search_cli.SEARCH_TOOL])

    def test_read_command_removed(self):
        with self.assertRaises(SystemExit):
            self._run(["read", "https://example.com/"])

    def test_empty_query_exit2(self):
        called = []
        with mock.patch.object(dsh_search_cli, "load_config", return_value=self._cfg), mock.patch.object(
            dsh_search_cli, "send_message", lambda *a: called.append(a)
        ):
            code, out, err = self._run(["search", "   "])
        self.assertEqual(code, 2)
        self.assertEqual(called, [])

    def test_env_path_missing_exit2(self):
        missing = os.path.join(tempfile.mkdtemp(), "nope.env")
        code, out, err = self._run(["search", "q", "--env", missing])
        self.assertEqual(code, 2)
        self.assertIn("--env", err)

    def test_env_path_is_directory_exit2(self):
        d = tempfile.mkdtemp()
        code, out, err = self._run(["search", "q", "--env", d])
        self.assertEqual(code, 2)
        self.assertIn("--env", err)

    def test_non_positive_limits_exit2(self):
        for argv in (["search", "q", "--timeout", "0"], ["search", "q", "--max-tokens", "0"]):
            code, out, err = self._run(argv)
            self.assertEqual(code, 2, argv)

    def test_api_key_not_accepted_as_cli_argument(self):
        # --api-key 会暴露在进程列表中，必须移除
        with self.assertRaises(SystemExit) as cm:
            dsh_search_cli._build_parser().parse_args(["search", "q", "--api-key", "sk-x"])
        self.assertEqual(cm.exception.code, 2)

    def test_send_message_lean_adds_brevity_hint(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return {"content": []}

        cfg = dsh_search_cli.Config("https://gw/", "sk", "m")
        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.send_message(
                cfg, "q", dsh_search_cli.SEARCH_TOOL, 100, 10.0, lean=True
            )
        content = captured["body"]["messages"][0]["content"]
        self.assertIn("q", content)

    def test_send_message_lean_hint_mentions_brevity(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return {"content": []}

        cfg = dsh_search_cli.Config("https://gw/", "sk", "m")
        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.send_message(
                cfg, "q", dsh_search_cli.SEARCH_TOOL, 100, 10.0, lean=True
            )
        content = captured["body"]["messages"][0]["content"]
        self.assertIn("简洁", content)

    def test_lean_flag_sets_default_max_tokens(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["body"] = body
            return self._resp

        with mock.patch.object(
            dsh_search_cli, "load_config", return_value=self._cfg
        ), mock.patch.object(dsh_search_cli, "_http_post", fake):
            code, out, err = self._run(["search", "q", "--lean"])
        self.assertEqual(code, 0)
        self.assertLess(captured["body"]["max_tokens"], 4096)

    def test_api_key_from_stdin(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["key"] = headers["x-api-key"]
            return self._resp

        # 走真实 load_config，仅把 .env 查找目录指向临时目录，确保 key 只能来自 stdin
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, ".env"), "w", encoding="utf-8") as f:
            f.write("BASE_URL=https://gw/\nAPI_KEY=sk-from-env\n")
        with mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [tmp]), mock.patch.object(
            dsh_search_cli, "_http_post", fake
        ), mock.patch("sys.stdin", io.StringIO("sk-from-stdin\n")):
            code, out, err = self._run(["search", "q", "--api-key-stdin"])
        self.assertEqual(code, 0, err)
        self.assertEqual(captured["key"], "sk-from-stdin")


class CostTest(unittest.TestCase):
    def test_compute_cost_full_breakdown(self):
        usage = {
            "input_tokens": 14740,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 384,
            "output_tokens": 229,
        }
        cost = dsh_search_cli.compute_cost(usage)
        self.assertAlmostEqual(cost.input, 14740 * 2.0 / 1_000_000)
        self.assertAlmostEqual(cost.cache_read, 384 * 0.04 / 1_000_000)
        self.assertAlmostEqual(cost.output, 229 * 8.0 / 1_000_000)
        self.assertAlmostEqual(cost.cache_creation, 0.0)
        # 14740×2 + 384×0.04 + 229×8 = 31327.36（单位 1e-6 元）
        self.assertAlmostEqual(cost.total, 0.03132736, places=9)

    def test_compute_cost_cache_creation_priced_as_input(self):
        cost = dsh_search_cli.compute_cost({"cache_creation_input_tokens": 1_000_000})
        self.assertAlmostEqual(cost.cache_creation, 2.0)
        self.assertAlmostEqual(cost.total, 2.0)

    def test_compute_cost_missing_fields_are_zero(self):
        cost = dsh_search_cli.compute_cost({})
        self.assertEqual(cost.total, 0.0)

    def test_format_json_includes_cost(self):
        result = dsh_search_cli.SearchResult(
            "a", [], {"input_tokens": 1_000_000, "output_tokens": 0}, "m"
        )
        out = json.loads(dsh_search_cli.format_json(result))
        self.assertAlmostEqual(out["cost"]["total"], 2.0)
        self.assertIn("input", out["cost"])

    def test_format_pretty_includes_cost_line(self):
        result = dsh_search_cli.SearchResult(
            "答案",
            [],
            {"input_tokens": 14740, "cache_read_input_tokens": 384, "output_tokens": 229},
            "m",
        )
        text = dsh_search_cli.format_pretty(result)
        self.assertIn("用量", text)
        self.assertIn("0.0313", text)
        self.assertIn("14740", text)


class RuntimeConfTest(unittest.TestCase):
    """runtime.conf 必须存在，Command 的形态须是「解释器 + CLI 脚本」。

    仓库里的副本是**脱敏模板**（Command 用占位路径，不含任何本机信息），
    所以只校验形态；真实绝对路径由 install.ps1 / install.sh 在安装时写入，
    那种形态必须两段都指向存在的文件。
    """

    def setUp(self):
        self._conf = dsh_search_cli.default_runtime_conf_path()

    def _parse(self):
        return dsh_search_cli.parse_runtime_conf(self._conf)

    def test_runtime_conf_exists(self):
        self.assertTrue(os.path.isfile(self._conf), "缺少 runtime.conf")

    def test_runtime_conf_has_required_keys(self):
        fields = self._parse()
        self.assertEqual(fields.get("runtime"), "python")
        self.assertTrue(fields.get("command"), "runtime.conf 缺少 Command")

    def test_command_has_interpreter_and_script(self):
        parts = self._parse()["command"].split()
        self.assertEqual(len(parts), 2, "Command 应正好是「解释器 脚本」两段")
        self.assertRegex(parts[0], r"python(\.exe)?$", f"第一段不像解释器：{parts[0]}")
        self.assertTrue(parts[1].endswith("dsh_search_cli.py"), f"第二段不是 CLI 脚本：{parts[1]}")

    def test_installer_generated_command_resolves(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        conf = os.path.join(tmp, "runtime.conf")
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dsh_search_cli.py")
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write(f"Runtime: python\nCommand: {sys.executable} {script}\nMode: api\n")
        parts = dsh_search_cli.parse_runtime_conf(conf)["command"].split()
        self.assertEqual(len(parts), 2, "Command 应含解释器与脚本路径")
        self.assertTrue(os.path.isfile(parts[0]), f"解释器不存在：{parts[0]}")
        self.assertTrue(os.path.isfile(parts[1]), f"脚本不存在：{parts[1]}")


class LogTest(unittest.TestCase):
    """日志：默认开启、默认目录 skill/logs、按 YYYY-MM-DD.log 分文件、绝不写入密钥。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self._conf = os.path.join(self._tmp, "runtime.conf")

    def _write_conf(self, body):
        with open(self._conf, "w", encoding="utf-8") as f:
            f.write(body)

    def test_defaults_when_conf_absent(self):
        settings = dsh_search_cli.load_log_settings(os.path.join(self._tmp, "nope.conf"))
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.dir, os.path.join(self._tmp, "logs"))

    def test_defaults_when_conf_has_no_log_keys(self):
        self._write_conf("Runtime: python\nCommand: x y\n")
        settings = dsh_search_cli.load_log_settings(self._conf)
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.dir, os.path.join(self._tmp, "logs"))

    def test_can_disable(self):
        self._write_conf("Log: false\n")
        self.assertFalse(dsh_search_cli.load_log_settings(self._conf).enabled)

        self._write_conf("Log: 0\n")
        self.assertFalse(dsh_search_cli.load_log_settings(self._conf).enabled)

        self._write_conf("Log: no\n")
        self.assertFalse(dsh_search_cli.load_log_settings(self._conf).enabled)

    def test_enabled_values(self):
        for raw in ("true", "1", "yes", "on"):
            self._write_conf(f"Log: {raw}\n")
            self.assertTrue(
                dsh_search_cli.load_log_settings(self._conf).enabled, msg=raw
            )

    def test_custom_log_dir(self):
        custom = os.path.join(self._tmp, "mylogs")
        self._write_conf(f"LogDir: {custom}\n")
        self.assertEqual(dsh_search_cli.load_log_settings(self._conf).dir, custom)

    def test_relative_log_dir_resolves_against_skill_dir(self):
        self._write_conf("LogDir: logs\n")
        settings = dsh_search_cli.load_log_settings(self._conf)
        self.assertEqual(settings.dir, os.path.join(self._tmp, "logs"))

    def test_write_creates_dir_and_dated_file(self):
        log_dir = os.path.join(self._tmp, "logs")
        dsh_search_cli.write_log(log_dir, "search ok")
        today = datetime.date.today().strftime("%Y-%m-%d")
        path = os.path.join(log_dir, f"{today}.log")
        self.assertTrue(os.path.isfile(path))
        with open(path, encoding="utf-8") as f:
            self.assertIn("search ok", f.read())

    def test_write_appends(self):
        log_dir = os.path.join(self._tmp, "logs")
        dsh_search_cli.write_log(log_dir, "first")
        dsh_search_cli.write_log(log_dir, "second")
        today = datetime.date.today().strftime("%Y-%m-%d")
        with open(os.path.join(log_dir, f"{today}.log"), encoding="utf-8") as f:
            body = f.read()
        self.assertIn("first", body)
        self.assertIn("second", body)
        self.assertLess(body.index("first"), body.index("second"))

    def test_write_log_failure_does_not_raise(self):
        # 日志目录不可创建时不得影响主流程
        blocker = os.path.join(self._tmp, "blocker")
        with open(blocker, "w", encoding="utf-8") as f:
            f.write("x")
        dsh_search_cli.write_log(os.path.join(blocker, "logs"), "msg")

    def test_never_writes_api_key(self):
        log_dir = os.path.join(self._tmp, "logs")
        dsh_search_cli.write_log(log_dir, "done", api_key="sk-secret-123")
        today = datetime.date.today().strftime("%Y-%m-%d")
        with open(os.path.join(log_dir, f"{today}.log"), encoding="utf-8") as f:
            self.assertNotIn("sk-secret-123", f.read())

    def test_redact_strips_key_from_text(self):
        text = "Authorization: Bearer sk-abcdef123456 failed"
        out = dsh_search_cli.redact(text, "sk-abcdef123456")
        self.assertNotIn("sk-abcdef123456", out)
        self.assertIn("***", out)


class ConsoleEncodingTest(unittest.TestCase):
    """stdout 编码不支持目标字符时（如 Windows 上 GBK 控制台），不得崩溃。"""

    def _gbk_stdout(self):
        """模拟一个 GBK 编码、遇到不可编码字符就抛错的标准输出流。"""
        self._raw = io.BytesIO()

        class GbkStream(io.TextIOWrapper):
            def __init__(self):
                super().__init__(self_raw, encoding="gbk", newline="")

            def isatty(self):
                # 真实控制台是 tty：_reconfigure_stdout 不会去改它的编码
                return True

        self_raw = self._raw
        return GbkStream()

    def _decoded(self):
        return self._raw.getvalue().decode("gbk")

    def test_emoji_does_not_crash_on_gbk_stdout(self):
        stream = self._gbk_stdout()
        # 先确认这个替身确实会复现问题
        with self.assertRaises(UnicodeEncodeError):
            stream.write("📉")
        stream.detach()

        stream = self._gbk_stdout()
        with mock.patch("sys.stdout", stream):
            dsh_search_cli._safe_print("涨跌 📉 中文字")
            stream.flush()
        self.assertIn("中文字", self._decoded())

    def test_safe_print_keeps_plain_text(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            dsh_search_cli._safe_print("普通中文，无 emoji")
        self.assertEqual(out.getvalue(), "普通中文，无 emoji\n")

    def test_reconfigure_stdout_falls_back_when_impossible(self):
        # 不能重新配置的流（无 reconfigure()）也不能抛异常
        class Dumb:
            encoding = "gbk"

            def __init__(self):
                self.written = []

            def write(self, s):
                self.written.append(s)

            def flush(self):
                pass

        dumb = Dumb()
        dsh_search_cli._reconfigure_stdout(dumb)
        dumb.write("ok")

    def test_main_survives_gbk_stdout(self):
        """整条 main 路径在 GBK 控制台下不崩溃。"""
        stream = self._gbk_stdout()
        result = dsh_search_cli.SearchResult(
            "答案有 emoji 📉 和中文",
            [],
            {"input_tokens": 10, "output_tokens": 5},
            "m",
        )
        with mock.patch("sys.stdout", stream), mock.patch.object(
            dsh_search_cli, "send_message", return_value={}
        ), mock.patch.object(
            dsh_search_cli, "parse_response", return_value=result
        ), mock.patch.object(
            dsh_search_cli, "load_config", return_value=dsh_search_cli.Config("http://x", "k", "m")
        ), mock.patch.object(
            dsh_search_cli, "load_log_settings",
            return_value=dsh_search_cli.LogSettings(False, ""),
        ), mock.patch.object(
            dsh_search_cli, "load_runtime_settings",
            return_value=dsh_search_cli.RuntimeSettings("tools", None),
        ), mock.patch("sys.stdin", io.StringIO()):
            code = dsh_search_cli.main(["search", "测试"])
        self.assertEqual(code, 0)
        stream.flush()
        self.assertIn("答案有", self._decoded())


class PipedEncodingTest(unittest.TestCase):
    """重定向 / 管道输出必须是 UTF-8。

    真实终端由 Python 走 WriteConsoleW，编码无关紧要；但只要 stdout 不是终端，
    Python 就退回 locale 编码（中文 Windows 是 GBK），而消费方——PowerShell 7、
    harness、jq、cat——普遍按 UTF-8 解码，中文会整片变成乱码。
    这里用子进程复现管道场景，严格按 UTF-8 解码。
    """

    def test_help_is_utf8_when_piped(self):
        cli = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dsh_search_cli.py")
        proc = subprocess.run([sys.executable, cli, "--help"], capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # 严格解码：GBK 字节会在这里抛 UnicodeDecodeError
        text = proc.stdout.decode("utf-8")
        self.assertIn("联网检索", text)
        self.assertNotIn("\ufffd", text)


class QueryLogTest(unittest.TestCase):
    """日志需记录查询正文：截断 200 字、换行转义、同一条日志内。"""

    def test_short_query_kept_verbatim(self):
        self.assertEqual(dsh_search_cli.format_query_for_log("今天A股行情"), "今天A股行情")

    def test_truncates_at_200_chars(self):
        long_text = "字" * 300
        out = dsh_search_cli.format_query_for_log(long_text)
        self.assertLessEqual(len(out), 203)
        self.assertTrue(out.endswith("..."))
        self.assertEqual(out[:200], "字" * 200)

    def test_exactly_200_not_truncated(self):
        text = "字" * 200
        self.assertEqual(dsh_search_cli.format_query_for_log(text), text)

    def test_newlines_escaped(self):
        out = dsh_search_cli.format_query_for_log("第一行\n第二行\r\n第三行")
        self.assertNotIn("\n", out)
        self.assertNotIn("\r", out)
        self.assertIn("\\n", out)

    def test_whitespace_collapsed(self):
        self.assertEqual(dsh_search_cli.format_query_for_log("  a   b  "), "a b")

    def test_empty_query(self):
        self.assertEqual(dsh_search_cli.format_query_for_log(""), "")

    def test_url_query_logged(self):
        url = "https://example.com/a?b=1"
        self.assertEqual(dsh_search_cli.format_query_for_log(url), url)

    def test_success_log_contains_query(self):
        log_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, log_dir, True)
        dsh_search_cli.write_log(log_dir, "search 成功 查询=今天A股行情")
        today = datetime.date.today().strftime("%Y-%m-%d")
        with open(os.path.join(log_dir, f"{today}.log"), encoding="utf-8") as f:
            self.assertIn("今天A股行情", f.read())


class LogQuerySwitchTest(unittest.TestCase):
    """runtime.conf 的 LogQuery 控制是否记录查询正文，缺省为 true。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self._conf = os.path.join(self._tmp, "runtime.conf")

    def _write_conf(self, body):
        with open(self._conf, "w", encoding="utf-8") as f:
            f.write(body)

    def test_default_enabled(self):
        settings = dsh_search_cli.load_log_settings(self._conf)
        self.assertTrue(settings.query)

    def test_can_disable(self):
        self._write_conf("LogQuery: false\n")
        self.assertFalse(dsh_search_cli.load_log_settings(self._conf).query)

    def test_false_values(self):
        for raw in ("false", "0", "no", "off"):
            self._write_conf(f"LogQuery: {raw}\n")
            self.assertFalse(
                dsh_search_cli.load_log_settings(self._conf).query, msg=raw
            )

    def test_true_values(self):
        for raw in ("true", "1", "yes", "on"):
            self._write_conf(f"LogQuery: {raw}\n")
            self.assertTrue(
                dsh_search_cli.load_log_settings(self._conf).query, msg=raw
            )

    def test_query_independent_of_log_switch(self):
        # Log 关闭但 LogQuery 开启时，query 仍为 True（两开关互不影响）
        self._write_conf("Log: false\nLogQuery: true\n")
        settings = dsh_search_cli.load_log_settings(self._conf)
        self.assertFalse(settings.enabled)
        self.assertTrue(settings.query)

    def test_disabled_omits_query_text_from_success_log(self):
        log_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, log_dir, True)
        result = dsh_search_cli.SearchResult(
            "答案", [], {"input_tokens": 1, "output_tokens": 1}, "m"
        )
        with mock.patch.object(
            dsh_search_cli, "send_message", return_value={}
        ), mock.patch.object(
            dsh_search_cli, "parse_response", return_value=result
        ), mock.patch.object(
            dsh_search_cli, "load_config",
            return_value=dsh_search_cli.Config("http://x", "k", "m"),
        ), mock.patch.object(
            dsh_search_cli, "load_log_settings",
            return_value=dsh_search_cli.LogSettings(True, log_dir, query=False),
        ), mock.patch.object(
            dsh_search_cli, "load_runtime_settings",
            return_value=dsh_search_cli.RuntimeSettings("tools", None),
        ), mock.patch("sys.stdout", io.StringIO()), mock.patch(
            "sys.stdin", io.StringIO()
        ):
            code = dsh_search_cli.main(["search", "机密查询内容"])
        self.assertEqual(code, 0)
        today = datetime.date.today().strftime("%Y-%m-%d")
        with open(os.path.join(log_dir, f"{today}.log"), encoding="utf-8") as f:
            body = f.read()
        self.assertIn("成功", body)
        self.assertNotIn("机密查询内容", body)


class RuntimeModeTest(unittest.TestCase):
    """runtime.conf 的 Mode / SearchApiBaseURL 解析。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self._conf = os.path.join(self._tmp, "runtime.conf")

    def _write(self, body):
        with open(self._conf, "w", encoding="utf-8") as f:
            f.write(body)

    def test_default_mode_is_api(self):
        self.assertEqual(dsh_search_cli.load_runtime_settings(self._conf).mode, "api")

    def test_mode_tools(self):
        self._write("Mode: tools\n")
        self.assertEqual(dsh_search_cli.load_runtime_settings(self._conf).mode, "tools")

    def test_mode_case_and_space_insensitive(self):
        self._write("Mode:   API  \n")
        self.assertEqual(dsh_search_cli.load_runtime_settings(self._conf).mode, "api")

    def test_invalid_mode_raises(self):
        self._write("Mode: banana\n")
        with self.assertRaises(dsh_search_cli.MissingConfigError):
            dsh_search_cli.load_runtime_settings(self._conf)

    def test_search_api_base_url(self):
        self._write("SearchApiBaseURL: https://gw/v1/tools\n")
        settings = dsh_search_cli.load_runtime_settings(self._conf)
        self.assertEqual(settings.search_api_base_url, "https://gw/v1/tools")

    def test_search_api_base_url_absent(self):
        self.assertIsNone(
            dsh_search_cli.load_runtime_settings(self._conf).search_api_base_url
        )


class DeriveBaseTest(unittest.TestCase):
    """SearchApiBaseURL 未配置时，按 BASE_URL 的 origin 推导。"""

    def test_plain_origin(self):
        self.assertEqual(
            dsh_search_cli.derive_search_api_base("https://gw.example.com/"),
            "https://gw.example.com/v1/tools",
        )

    def test_keeps_port(self):
        self.assertEqual(
            dsh_search_cli.derive_search_api_base("http://127.0.0.1:8080/v1"),
            "http://127.0.0.1:8080/v1/tools",
        )

    def test_drops_path(self):
        self.assertEqual(
            dsh_search_cli.derive_search_api_base("https://gw.example.com/anthropic"),
            "https://gw.example.com/v1/tools",
        )

    def test_empty_returns_empty(self):
        self.assertEqual(dsh_search_cli.derive_search_api_base(""), "")


class ApiCredentialTest(unittest.TestCase):
    """api 模式的凭据解析：SEARCH_API_KEY 优先，回落 API_KEY。"""

    def _settings(self, base=None):
        return dsh_search_cli.RuntimeSettings("api", base)

    def test_search_key_preferred(self):
        base, key = dsh_search_cli.resolve_api_credentials(
            self._settings("https://gw/v1/tools"),
            {"SEARCH_API_KEY": "sk-search", "API_KEY": "sk-other"},
        )
        self.assertEqual(base, "https://gw/v1/tools")
        self.assertEqual(key, "sk-search")

    def test_falls_back_to_api_key(self):
        _, key = dsh_search_cli.resolve_api_credentials(
            self._settings("https://gw/v1/tools"), {"API_KEY": "sk-other"}
        )
        self.assertEqual(key, "sk-other")

    def test_derives_base_from_base_url(self):
        base, _ = dsh_search_cli.resolve_api_credentials(
            self._settings(None), {"API_KEY": "k", "BASE_URL": "https://gw.example.com/"}
        )
        self.assertEqual(base, "https://gw.example.com/v1/tools")

    def test_missing_base_falls_back_to_official(self):
        base, _ = dsh_search_cli.resolve_api_credentials(self._settings(None), {"API_KEY": "k"})
        self.assertEqual(base, dsh_search_cli.DEFAULT_SEARCH_API_BASE)

    def test_missing_key_raises(self):
        with self.assertRaises(dsh_search_cli.MissingConfigError):
            dsh_search_cli.resolve_api_credentials(self._settings("https://gw/v1/tools"), {})


class ApiSearchTest(unittest.TestCase):
    """Search API 调用与结果解析。"""

    def test_request_shape(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured.update(url=url, headers=headers, body=body, timeout=timeout)
            return {"results": []}

        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.search_api("https://gw/v1/tools", "sk", "hello", 5, 9.0)

        self.assertEqual(captured["url"], "https://gw/v1/tools/search")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk")
        self.assertEqual(
            captured["body"], {"query": "hello", "count": 5, "need_content": False}
        )
        self.assertEqual(captured["timeout"], 9.0)

    def test_trailing_slash_base(self):
        captured = {}

        def fake(url, headers, body, timeout):
            captured["url"] = url
            return {"results": []}

        with mock.patch.object(dsh_search_cli, "_http_post", fake):
            dsh_search_cli.search_api("https://gw/v1/tools/", "sk", "q", 1, 5.0)
        self.assertEqual(captured["url"], "https://gw/v1/tools/search")

    def test_parse_maps_fields(self):
        hits = dsh_search_cli.parse_search_api(
            {
                "results": [
                    {
                        "title": "T",
                        "url": "https://x",
                        "snippet": "S",
                        "summary": "M",
                        "date": "2026-10-17",
                        "site_name": "Site",
                    }
                ]
            }
        )
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].title, "T")
        self.assertEqual(hits[0].url, "https://x")
        self.assertEqual(hits[0].snippet, "S")
        self.assertEqual(hits[0].summary, "M")
        self.assertEqual(hits[0].date, "2026-10-17")
        self.assertEqual(hits[0].site_name, "Site")

    def test_parse_missing_optional_fields(self):
        hits = dsh_search_cli.parse_search_api({"results": [{"title": "T"}]})
        self.assertEqual(hits[0].url, "")
        self.assertIsNone(hits[0].date)

    def test_parse_empty(self):
        self.assertEqual(dsh_search_cli.parse_search_api({"results": []}), [])

    def test_parse_bad_shape(self):
        with self.assertRaises(dsh_search_cli.GatewayError):
            dsh_search_cli.parse_search_api({"results": "nope"})

    def test_parse_missing_results_key(self):
        with self.assertRaises(dsh_search_cli.GatewayError):
            dsh_search_cli.parse_search_api({})

    def test_parse_skips_non_dict_items(self):
        hits = dsh_search_cli.parse_search_api({"results": ["x", {"title": "T"}]})
        self.assertEqual(len(hits), 1)


class ApiFormatTest(unittest.TestCase):
    """api 模式输出格式。"""

    def _hits(self):
        return [
            dsh_search_cli.SearchHit("标题一", "https://a", "短摘", "长摘要", "2026-10-17", "站点"),
            dsh_search_cli.SearchHit("标题二", "https://b", "短摘2", "长摘要2", None, None),
        ]

    def test_json_shape(self):
        out = json.loads(dsh_search_cli.format_api_json("我的问题", self._hits()))
        self.assertEqual(out["mode"], "api")
        self.assertEqual(out["query"], "我的问题")
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(out["results"][0]["title"], "标题一")
        self.assertEqual(out["results"][0]["url"], "https://a")
        self.assertEqual(out["results"][0]["snippet"], "短摘")
        self.assertEqual(out["results"][0]["site_name"], "站点")

    def test_pretty_lists_results(self):
        text = dsh_search_cli.format_api_pretty("我的问题", self._hits())
        self.assertIn("我的问题", text)
        self.assertIn("标题一", text)
        self.assertIn("https://a", text)
        self.assertIn("2", text)

    def test_pretty_empty(self):
        text = dsh_search_cli.format_api_pretty("我的问题", [])
        self.assertIn("我的问题", text)
        self.assertIn("0", text)


class ApiCliTest(unittest.TestCase):
    """api 模式下 main 的行为。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, True)
        with open(os.path.join(self._tmp, "runtime.conf"), "w", encoding="utf-8") as f:
            f.write("Mode: api\nSearchApiBaseURL: https://gw/v1/tools\n")
        with open(os.path.join(self._tmp, ".env"), "w", encoding="utf-8") as f:
            f.write("API_KEY=sk-test\n")
        self._patch = mock.patch.object(dsh_search_cli, "SEARCH_DIRS", [self._tmp])
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self._conf_patch = mock.patch.object(
            dsh_search_cli, "default_runtime_conf_path",
            return_value=os.path.join(self._tmp, "runtime.conf"),
        )
        self._conf_patch.start()
        self.addCleanup(self._conf_patch.stop)
        for key in ("BASE_URL", "API_KEY", "SEARCH_API_KEY", "MODEL"):
            os.environ.pop(key, None)

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = dsh_search_cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_outputs_results(self):
        hits = [dsh_search_cli.SearchHit("T", "https://x", "S", "M", "2026-10-17", "N")]
        with mock.patch.object(dsh_search_cli, "search_api", return_value=hits):
            code, out, err = self._run(["search", "问题"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["mode"], "api")
        self.assertEqual(data["results"][0]["url"], "https://x")

    def test_pretty_flag(self):
        hits = [dsh_search_cli.SearchHit("T", "https://x", "S", "M", None, None)]
        with mock.patch.object(dsh_search_cli, "search_api", return_value=hits):
            code, out, err = self._run(["search", "问题", "--pretty"])
        self.assertEqual(code, 0, err)
        self.assertIn("T", out)
        self.assertIn("https://x", out)

    def test_rejects_model_option(self):
        code, out, err = self._run(["search", "问题", "--model", "x"])
        self.assertEqual(code, 2)
        self.assertIn("--model", err)

    def test_rejects_max_tokens_option(self):
        code, out, err = self._run(["search", "问题", "--max-tokens", "100"])
        self.assertEqual(code, 2)
        self.assertIn("--max-tokens", err)

    def test_rejects_lean_option(self):
        code, out, err = self._run(["search", "问题", "--lean"])
        self.assertEqual(code, 2)
        self.assertIn("--lean", err)

    def test_empty_query_exit2(self):
        code, out, err = self._run(["search", "  "])
        self.assertEqual(code, 2)

    def test_count_option_used(self):
        captured = {}

        def fake(base, key, query, count, timeout):
            captured["count"] = count
            return []

        with mock.patch.object(dsh_search_cli, "search_api", fake):
            code, _, err = self._run(["search", "问题", "--count", "3"])
        self.assertEqual(code, 0, err)
        self.assertEqual(captured["count"], 3)

    def test_count_out_of_range_exit2(self):
        code, out, err = self._run(["search", "问题", "--count", "99"])
        self.assertEqual(code, 2)

    def test_gateway_error_exit3(self):
        with mock.patch.object(
            dsh_search_cli, "search_api", side_effect=dsh_search_cli.GatewayError("boom")
        ):
            code, out, err = self._run(["search", "问题"])
        self.assertEqual(code, 3)
        self.assertIn("boom", err)


if __name__ == "__main__":
    unittest.main()
