"""Test-only MCP stdio server with scripted T14/T15 providers for T21.

This is not a production server and is never imported by the example client.
The real T20 server is started unchanged; only the deterministic extraction
and verification providers are replaced for the synthetic MA/RA fixtures.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

DATA_START = "<<<ARLE_UNTRUSTED_DATA_JSON_v1>>>"
DATA_END = "<<<END_ARLE_UNTRUSTED_DATA_JSON_v1>>>"


def _parse_prompt_data(prompt: str) -> dict:
    start = prompt.find(DATA_START)
    if start < 0:
        raise ValueError("prompt has no untrusted data block")
    cursor = start + len(DATA_START)
    while cursor < len(prompt) and prompt[cursor].isspace():
        cursor += 1
    data, end = json.JSONDecoder().raw_decode(prompt, cursor)
    if not prompt[end:].lstrip().startswith(DATA_END):
        raise ValueError("prompt data block is not closed")
    return data


class ScriptedExtractionProvider:
    name = "t21-fixture"

    def __init__(self, specs_by_work):
        self.specs_by_work = dict(specs_by_work)

    def generate_json(self, prompt, schema, limits):
        data = _parse_prompt_data(prompt)
        work_id = data["work_id"]
        passage_id = data["passages"][0]["passage_id"]
        spec = self.specs_by_work[work_id]
        fields = [
            {
                "name": spec["metric"],
                "value": spec["value"],
                "evidence_ids": [passage_id],
                "status": "reported",
            }
        ]
        for name in ("version", "baseline", "task"):
            fields.append(
                {
                    "name": name,
                    "value": spec[name],
                    "evidence_ids": [passage_id],
                    "status": "reported",
                }
            )
        claim = {
            "claim_id": "c1",
            "kind": "author_report",
            "proposition": spec["proposition"],
            "scope": dict(spec["scope"]),
            "fields": fields,
            "evidence_ids": [passage_id],
            "assessment": "unverified",
        }
        return json.dumps({"claims": [claim]}, ensure_ascii=False)


class ScriptedVerifierProvider:
    name = "t21-fixture-verifier"

    def generate_json(self, prompt, schema, limits):
        data = _parse_prompt_data(prompt)
        relations = [
            {
                "evidence_id": item["evidence_id"],
                "relation": "supported",
                "reason": "T21 scripted fixture verifier: this synthetic passage is taken as supporting the claim.",
            }
            for item in data["evidence"]
        ]
        return json.dumps({"relations": relations}, ensure_ascii=False)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--specs", required=True)
    args = parser.parse_args(argv)
    specs = json.loads(Path(args.specs).read_text(encoding="utf-8"))

    import arle.analysis.verify as verify_module
    import arle.providers.generation as generation_module
    from arle.cli import main as arle_main

    extractor = ScriptedExtractionProvider(specs)
    verifier = ScriptedVerifierProvider()

    def _build_provider(*flags, **keyword):
        return extractor

    def _build_verifier(*flags, **keyword):
        return verifier

    generation_module.build_provider = _build_provider
    verify_module.build_verifier_provider = _build_verifier
    return arle_main(["--db", args.db, "serve-mcp"])


if __name__ == "__main__":
    raise SystemExit(main())
