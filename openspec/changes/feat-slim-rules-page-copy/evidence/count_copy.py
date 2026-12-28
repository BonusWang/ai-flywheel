#!/usr/bin/env python3
"""Count visible explanatory copy for the 规则与规矩 page with one fixed method.

Method:
- Policy copy: len() of description, every rule string and every trigger keyword
  (including punctuation and internal spaces). Structural keys, policy_id, name,
  tag, enabled, comments and status values are excluded.
- Frontend copy: len() of each string in the manifest JSON (including punctuation
  and internal spaces). Template strings are counted with N=1.
- Rendered injection previews duplicate the policy rule strings already counted
  at their source, so they are not counted again.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

SECTIONS = ("fast", "baseline", "execution", "deep")


def count_policy(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    detail: dict[str, dict] = {}
    total = 0
    desc = str(data.get("description") or "")
    detail["description"] = {"count": 1, "chars": len(desc)}
    total += len(desc)
    for section in SECTIONS:
        cfg = data.get(section)
        if not isinstance(cfg, dict):
            continue
        rules = cfg.get("rules") or []
        rules_chars = sum(len(str(rule)) for rule in rules)
        detail[f"{section}.rules"] = {"count": len(rules), "chars": rules_chars}
        total += rules_chars
        keywords = cfg.get("trigger_keywords")
        if isinstance(keywords, list):
            kw_chars = sum(len(str(kw)) for kw in keywords)
            detail[f"{section}.trigger_keywords"] = {
                "count": len(keywords),
                "chars": kw_chars,
            }
            total += kw_chars
    return {"path": str(path), "total": total, "detail": detail}


def count_frontend(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    items = manifest["items"]
    for item in items:
        expected = len(item["text"])
        if item.get("chars") not in (None, expected):
            raise ValueError(f"{item['id']}: chars {item['chars']} != len(text) {expected}")
        item["chars"] = expected
    return {
        "path": str(path),
        "count": len(items),
        "total": sum(item["chars"] for item in items),
        "items": items,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--frontend", required=True, type=Path)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    policy = count_policy(args.policy)
    frontend = count_frontend(args.frontend)
    result = {
        "policy": policy,
        "frontend": frontend,
        "combined_total": policy["total"] + frontend["total"],
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.write_text(text, encoding="utf-8")
    print(f"policy:   {policy['total']:5d} chars  {policy['detail']}")
    print(f"frontend: {frontend['total']:5d} chars  {frontend['count']} strings")
    print(f"combined: {result['combined_total']:5d} chars")
    return 0


if __name__ == "__main__":
    sys.exit(main())
