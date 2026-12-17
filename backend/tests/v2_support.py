"""Shared helpers of the compiler V2 tests (not a test module). Synthetic fixture only; nothing calls AWS."""
import json
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.policy.bedrock.config import BedrockConfig, V2Settings  # noqa: E402
from app.policy.v2.offline import OfflineV2Client, default_classify, default_enrich, default_extract, reply  # noqa: E402
from app.policy.shared.splitter import split_markdown  # noqa: E402
from app.policy.shared.units import build_inventory  # noqa: E402
from app.policy.shared.batching import build_batch  # noqa: E402
from app.policy.v2.runner import V2Pipeline  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "policy" / "fixtures" / "synthetic_v2_policy.md"
MD = FIXTURE.read_text(encoding="utf-8").replace("\r\n", "\n")
SRC = split_markdown(MD)
INV = build_inventory(SRC)


def key_of(fragment, inventory=INV, kind=None):
    found = [u for u in inventory.units if fragment in u.text and (kind is None or u.kind == kind)]
    assert len(found) == 1, f"{fragment!r}: {len(found)} unit"
    return found[0].unit_key


def config(pool=("m1", "m2")):
    return BedrockConfig(region="r", pool=tuple(pool))


def settings(**changes):
    return replace(V2Settings(), **changes)


def pipeline(client=None, pool=("m1", "m2"), sleeps=None, **changes):
    client = client or OfflineV2Client()
    sink = sleeps if sleeps is not None else []
    return V2Pipeline(config(pool), client, settings(**changes), sleep=sink.append, rng=lambda: 0.5), client


def run(client=None, markdown=MD, pool=("m1", "m2"), **changes):
    pipe, client = pipeline(client, pool, **changes)
    return pipe, client, pipe.run(split_markdown(markdown))


def batch_for(keys, stage="EXTRACT", inventory=INV):
    return build_batch(inventory, stage, 1, [inventory.get(k) for k in keys])


def truncated(text='{"schema_version":"2.0","items":[{"unit_id":"U000003","label":"REQ'):
    return reply(text, stop="max_tokens", tokens=(10, 4000))


def only(stage_default, **fixed):
    """Answer builder: the default answer of a stage with a function applied to it."""
    return stage_default


def payload_targets(prompt):
    from app.policy.v2.offline import sections_of

    units = sections_of(prompt)["units"]
    targets = units.get("targets", units.get("units", []))
    return [u["unit_id"] for u in targets]


__all__ = ["MD", "SRC", "INV", "key_of", "config", "settings", "pipeline", "run", "batch_for", "truncated", "payload_targets",
           "OfflineV2Client", "default_classify", "default_extract", "default_enrich", "reply", "json"]
