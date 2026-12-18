import json
from pathlib import Path

import pytest

from scripts.tunnel_helper import (
    build_cpolar_config,
    build_ssh_tunnel_cmd,
    parse_cpolar_log_urls,
    parse_cpolar_tunnels_api,
    parse_ssh_tunnel_url,
)


def test_build_cpolar_config_valid():
    cfg = build_cpolar_config(
        authtoken="  demo-token-123  ",
        tunnels={"controller": 8090, "livetalking": 8010},
        region="cn_top",
    )
    assert "authtoken: demo-token-123" in cfg
    assert "region: cn_top" in cfg
    assert "  controller:\n    proto: http\n    addr: 8090" in cfg
    assert "  livetalking:\n    proto: http\n    addr: 8010" in cfg


def test_build_cpolar_config_empty_token_raises():
    with pytest.raises(ValueError):
        build_cpolar_config(authtoken="   ", tunnels={"controller": 8090})


def test_parse_cpolar_tunnels_api_prefers_https():
    payload = {
        "tunnels": [
            {
                "name": "controller (http)",
                "public_url": "http://abc123.r1.cpolar.top",
                "config": {"addr": "http://localhost:8090"},
            },
            {
                "name": "controller",
                "public_url": "https://abc123.r1.cpolar.top/",
                "config": {"addr": "http://localhost:8090"},
            },
            {
                "name": "livetalking",
                "public_url": "https://def456.r1.cpolar.top",
                "config": {"addr": "8010"},
            },
        ]
    }
    res = parse_cpolar_tunnels_api(payload, {"controller": 8090, "livetalking": 8010})
    assert res == {
        "controller": "https://abc123.r1.cpolar.top",
        "livetalking": "https://def456.r1.cpolar.top",
    }


def test_parse_cpolar_log_urls_fallback():
    log = "\n".join(
        [
            't=2026-12-18 lvl=info msg="started tunnel" obj=tunnels name=controller addr=http://localhost:8090 url=http://a1.r1.cpolar.cn',
            't=2026-12-18 lvl=info msg="started tunnel" obj=tunnels name=controller addr=http://localhost:8090 url=https://a1.r1.cpolar.cn',
            't=2026-12-18 lvl=info msg="started tunnel" obj=tunnels name=livetalking addr=http://localhost:8010 url=https://b2.r1.cpolar.cn',
        ]
    )
    res = parse_cpolar_log_urls(log, {"controller": 8090, "livetalking": 8010})
    assert res == {
        "controller": "https://a1.r1.cpolar.cn",
        "livetalking": "https://b2.r1.cpolar.cn",
    }


def test_ssh_tunnel_cmd_and_url_parsing():
    lhr_cmd = build_ssh_tunnel_cmd(8090, "localhost.run")
    assert "nokey@localhost.run" in lhr_cmd
    assert "80:127.0.0.1:8090" in lhr_cmd

    pinggy_cmd = build_ssh_tunnel_cmd(8090, "pinggy")
    assert "a.pinggy.io" in pinggy_cmd
    assert "-R0:127.0.0.1:8090" in pinggy_cmd

    lhr_out = "2e6afd158003ae.app.lhr.life tunneled with tls termination, https://2e6afd158003ae.app.lhr.life\n"
    assert parse_ssh_tunnel_url(lhr_out, "localhost.run") == "https://2e6afd158003ae.app.lhr.life"

    pinggy_out = "https://hvyqj-34-142-198-103.run.pinggy-free.link\nhttps://tyttn-34-142-198-103.free.pinggy.net\n"
    assert parse_ssh_tunnel_url(pinggy_out, "pinggy") == "https://hvyqj-34-142-198-103.run.pinggy-free.link"


@pytest.mark.parametrize(
    "nb_rel",
    [
        "colab/LiveTalking_Mobile_OneTap.ipynb",
        "colab/LiveTalking_Douyin_OneClick.ipynb",
    ],
)
def test_colab_notebooks_valid_json_and_python_syntax(nb_rel: str):
    nb_path = Path(__file__).resolve().parent.parent / nb_rel
    data = json.loads(nb_path.read_text(encoding="utf-8"))
    all_code = []
    for cell in data["cells"]:
        if cell.get("cell_type") == "code":
            src = "".join(cell.get("source", []))
            has_magic = any(
                ln.lstrip().startswith(("!", "%")) for ln in src.splitlines()
            )
            if not has_magic:
                compile(src, f"{nb_rel}", "exec")
            all_code.append(src)
    joined = "\n".join(all_code)
    assert "CPOLAR_AUTHTOKEN" in joined
    assert "start_cpolar_tunnels" in joined
    assert "start_ssh_tunnel_with_fallback" in joined
