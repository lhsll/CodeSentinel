"""Adapter that executes the built-in rule packs over the inventory."""

from __future__ import annotations

from codesentinel.analyzers.base import AnalyzerAdapter, ScanContext
from codesentinel.analyzers.rulekit import Rule, RuleContext
from codesentinel.core.models import FindingDraft


class RulePackAdapter(AnalyzerAdapter):
    name = "rules"
    tool = "codesentinel-rules"
    requires_binary = None
    optional = False

    def __init__(self, packs: dict[str, list[Rule]]) -> None:
        self.packs = packs

    def analyze(self, ctx: ScanContext) -> list[FindingDraft]:
        rule_ctx = RuleContext()
        disabled = ctx.disabled_rules
        findings: list[FindingDraft] = []
        for sf in ctx.inventory.files:
            text = sf.read_text()
            for pack_name, rules in self.packs.items():
                for rule in rules:
                    if rule.meta.id in disabled:
                        continue
                    if sf.language not in rule.meta.languages:
                        continue
                    for hit in rule.check(sf, text, rule_ctx):
                        draft = hit.to_draft(rule.meta, sf, text, source=f"rules:{pack_name}")
                        draft.tags = [*draft.tags, f"pack:{pack_name}"]
                        findings.append(draft)
        return findings
