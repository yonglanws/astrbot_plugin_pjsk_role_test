from __future__ import annotations

import asyncio
from contextlib import contextmanager
import importlib.util
import sys
import threading
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def _isolated_plugin_main():
    astrbot = ModuleType("astrbot")
    api = ModuleType("astrbot.api")
    event_mod = ModuleType("astrbot.api.event")
    star_mod = ModuleType("astrbot.api.star")
    comp_mod = ModuleType("astrbot.api.message_components")
    core_mod = ModuleType("astrbot.core")
    sw_mod = ModuleType("astrbot.core.utils.session_waiter")

    class _Filter:
        @staticmethod
        def command(*_a, **_kw):
            return lambda fn: fn

    class _Logger:
        def __getattr__(self, _name):
            return lambda *_a, **_kw: None

    api.logger = _Logger()
    event_mod.filter = _Filter()
    event_mod.AstrMessageEvent = object
    star_mod.Context = object
    star_mod.Star = type("Star", (), {"__init__": lambda self, c=None: None})
    star_mod.register = lambda *_a, **_kw: (lambda cls: cls)
    comp_mod.Plain = lambda text="": ("plain", text)
    comp_mod.Image = type(
        "Image", (), {"fromFileSystem": staticmethod(lambda p: ("image", p))}
    )
    sw_mod.session_waiter = lambda *_a, **_kw: (lambda fn: fn)
    sw_mod.SessionController = object
    sw_mod.SessionFilter = object

    pkg = ModuleType("astrbot_plugin_pjsk_role_test")
    pkg.__path__ = [str(PLUGIN_ROOT)]
    stubs = {
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.event": event_mod,
        "astrbot.api.star": star_mod,
        "astrbot.api.message_components": comp_mod,
        "astrbot.core": core_mod,
        "astrbot.core.utils": ModuleType("astrbot.core.utils"),
        "astrbot.core.utils.session_waiter": sw_mod,
        "astrbot_plugin_pjsk_role_test": pkg,
    }
    with patch.dict(sys.modules, stubs):
        for sub in ("image_gen", "main"):
            spec = importlib.util.spec_from_file_location(
                f"astrbot_plugin_pjsk_role_test.{sub}", PLUGIN_ROOT / f"{sub}.py"
            )
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            sys.modules[f"astrbot_plugin_pjsk_role_test.{sub}"] = mod
            spec.loader.exec_module(mod)
        yield sys.modules["astrbot_plugin_pjsk_role_test.main"]


def test_send_result_offloads_generate_result_image_to_thread(monkeypatch, tmp_path):
    with _isolated_plugin_main() as mod:
        loop_thread_id = threading.get_ident()
        worker_threads: list[int] = []

        def fake_generate(user_avg, top, ranked, plugin_dir):
            worker_threads.append(threading.get_ident())
            out = tmp_path / "result_test.png"
            out.write_bytes(b"png")
            return str(out)

        monkeypatch.setattr(mod, "generate_result_image", fake_generate)

        plugin = mod.PjskGuessPersonaPlugin.__new__(mod.PjskGuessPersonaPlugin)
        plugin.plugin_dir = str(tmp_path)

        sent = []

        class FakeEvent:
            def chain_result(self, chain):
                return chain

            def plain_result(self, text):
                return text

            async def send(self, payload):
                sent.append(payload)

        scores = {d: 3 * count for d, count in mod.DIM_COUNTS.items()}
        asyncio.run(plugin._send_result(FakeEvent(), scores))

        assert len(sent) == 1
        assert worker_threads
        assert all(tid != loop_thread_id for tid in worker_threads)
