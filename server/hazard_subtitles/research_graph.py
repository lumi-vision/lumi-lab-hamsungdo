"""Traverse curated hazard, rule, evidence-card and PDF-passage relationships."""

import json
from collections import defaultdict, deque

from shared.config import PROJECT_ROOT


class ResearchGraph:
    def __init__(self, research, passage_metadata):
        self.rules = {rule["label"]: rule for rule in research["rules"]}
        self.rules_by_id = {rule["id"]: rule for rule in research["rules"]}
        self.cards = {card["id"]: card for card in research["sources"]}
        self.passage_metadata = passage_metadata

    def walk_rules(self, topics):
        """Yield (starting hazard type, rule path), including each component."""
        queue = deque((topic, (self.rules[topic]["id"],)) for topic in topics)
        while queue:
            topic, path = queue.popleft()
            yield topic, path
            for child in self.rules_by_id[path[-1]].get("components", ()):
                if child not in path:
                    queue.append((topic, (*path, child)))

    def passage_paths(self, walks, passages):
        """Follow rule-to-card and card-to-passage edges for this question."""
        by_card = defaultdict(list)
        for passage in passages:
            card_ids = passage["cards"]
            if isinstance(card_ids, str):
                card_ids = json.loads(card_ids)
            scope = self.passage_metadata.get(passage["id"].rsplit("-", 1)[0], {})
            for card_id in card_ids:
                by_card[card_id].append((passage["id"], scope.get("rules")))

        paths = defaultdict(list)
        for topic, path in walks:
            rule_id = path[-1]
            for card_id in self.rules_by_id[rule_id]["sources"]:
                for passage_id, allowed_rules in by_card[card_id]:
                    if allowed_rules is None or rule_id in allowed_rules:
                        paths[passage_id].append({
                            "topic": topic, "rule_ids": list(path), "card_id": card_id,
                            "passage_id": passage_id,
                        })
        return paths


def load_research_graph():
    research = json.loads((PROJECT_ROOT / "config/hazard_research.json").read_text(encoding="utf8"))
    manifest = json.loads((PROJECT_ROOT / "config/pdf_evidence.json").read_text(encoding="utf8"))
    return ResearchGraph(research, manifest["passage_metadata"])
