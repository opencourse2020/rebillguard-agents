"""Check the resolved pilot topology without starting a service or reading a secret."""

import json
import os
import subprocess


def main():
    env = {
        **os.environ,
        "P43_REVISION": "a" * 40,
        "P43_IMAGE_ID": "sha256:" + "b" * 64,
        "P43_DB_PASSWORD": "inert",
        "P43_DJANGO_KEY": "inert",
        "P43_OPENAI_FILE": "/dev/null",
    }
    result = subprocess.check_output(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "-f",
            "compose.p43a.yaml",
            "config",
            "--format",
            "json",
        ],
        env=env,
    )
    config = json.loads(result)
    assert config["name"] == "raos-p43a"
    services = config["services"]
    for name in ("app", "worker", "watchdog", "migrate", "egress"):
        assert services[name]["image"] == "raos-p43a:" + env["P43_REVISION"]
    for name, s in services.items():
        assert bool(s.get("secrets")) == (name == "worker")
        assert bool(s.get("ports")) == (name == "app")
        if name != "egress":
            assert all(config["networks"][net]["internal"] for net in s["networks"])
        if name in ("app", "worker", "watchdog", "migrate"):
            runtime = s["environment"]
            assert runtime["PGDATABASE"] == "raos_p43a" and runtime["PGHOST"] == "db"
            assert (
                runtime["RAOS_GMAIL_READ_ENABLED"]
                == runtime["RAOS_GMAIL_SEND_ENABLED"]
                == runtime["RAOS_EXTERNAL_ACTIONS"]
                == "disabled"
            )
            assert (runtime["RAOS_MODE"] == "standing_authorized") == (name == "worker")
    assert services["app"]["ports"][0]["host_ip"] == "127.0.0.1"
    assert set(services["egress"]["networks"]) == {"uplink", "tunnel"}
    assert "tunnel" in services["worker"]["networks"]
    print(
        "Pilot topology verified: one protected worker, fixed relay, isolated data services and loopback UI."
    )


if __name__ == "__main__":
    main()
