"""Traverse curated hazard, rule, evidence-card and PDF-passage relationships."""

import json
from collections import defaultdict, deque
from urllib.parse import quote

from shared.config import PROJECT_ROOT


def code_url(evidence):
    """커밋에 고정한 GitHub 링크와 줄 범위."""
    first, last = evidence["lines"]
    return (f"https://github.com/{evidence['repository']}/blob/{evidence['commit']}/"
            f"{quote(evidence['path'])}#L{first}-L{last}")


class ResearchGraph:
    def __init__(self, research, passage_metadata, documents=()):
        self.rules = {rule["label"]: rule for rule in research["rules"]}
        self.rules_by_id = {rule["id"]: rule for rule in research["rules"]}
        self.cards = {card["id"]: card for card in research["sources"]}
        self.passage_metadata = passage_metadata
        self.documents = {doc["id"]: doc for doc in documents}
        # 답변·참고 자료에 쓰는 카드: 어느 규칙의 출처에 있는 카드. 규칙에 잇지 않은 해석 주의 카드(F05-1)는
        # 기준 근거로 쓰지 않으므로 여기서 빠진다(위험 이유·임상 해석에서만 쓴다, 2026-12-10 사용자 결정).
        cited = {card_id for rule in research["rules"] for card_id in rule["sources"]}
        self.answer_cards = {k: v for k, v in self.cards.items() if k in cited}

    def answer_sources(self, rule):
        """규칙의 출처 카드 가운데 답변에 쓸 수 있는 것(rule은 규칙 dict)."""
        return [card_id for card_id in rule["sources"] if card_id in self.answer_cards]

    def source_link(self, card_id):
        """근거 카드의 원문 링크(명세 13 §4.3). 출처 유형마다 만들고 Notion 카드 링크는 쓰지 않는다.
        pdf: 문서 제목 + 쪽 + DOI(또는 공식 URL), web_snapshot: URL + 조회일, code: 커밋 고정 링크."""
        card = self.cards[card_id]
        head = f"{card_id} · {card['title']}"
        evidence = card.get("evidence")
        if evidence is None:
            raise ValueError(f"출처 유형이 없는 근거 카드입니다: {card_id}")
        kind = evidence["source_type"]
        if kind == "pdf":
            doc = self.documents[evidence["document_id"]]
            passages = [doc["passages"][i - 1] for i in evidence["passage_index"]]
            pages = sorted({p[0] for p in passages})
            # 인쇄 쪽도 PDF 쪽 순서로 쓴다(구절 등록 순서가 쪽 순서와 다를 수 있음: F25는 §5.7, §5.3, §5.4).
            printed = [p[1] for p in sorted(passages, key=lambda p: p[0]) if p[1] != "표기 없음"]
            where = f"PDF {'·'.join(map(str, pages))}쪽"
            if printed:
                where += f" (인쇄 {', '.join(dict.fromkeys(printed))})"
            url = doc["url"] + (f"#page={pages[0]}" if doc["url"].lower().endswith(".pdf") else "")
            return {"title": f"{head} · {doc['title']} · {where}", "url": url}
        if kind == "web_snapshot":
            return {"title": f"{head} · {evidence['section']} · {evidence['retrieved']} 조회", "url": evidence["url"]}
        if kind == "code":
            first, last = evidence["lines"]
            name = evidence["path"].rsplit("/", 1)[-1]
            return {"title": f"{head} · {evidence['repository']} {name} {first}–{last}줄 · 커밋 {evidence['commit'][:7]}",
                    "url": code_url(evidence)}
        raise ValueError(f"알 수 없는 출처 유형입니다: {kind}")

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
            for card_id in self.answer_sources(self.rules_by_id[rule_id]):
                for passage_id, allowed_rules in by_card[card_id]:
                    if allowed_rules is None or rule_id in allowed_rules:
                        paths[passage_id].append({
                            "topic": topic, "rule_ids": list(path), "card_id": card_id,
                            "passage_id": passage_id,
                        })
        return paths


def load_research_graph():
    research = json.loads((PROJECT_ROOT / "knowledge/sources/hazard_research.json").read_text(encoding="utf8"))
    manifest = json.loads((PROJECT_ROOT / "knowledge/sources/pdf_evidence.json").read_text(encoding="utf8"))
    return ResearchGraph(research, manifest["passage_metadata"], manifest["documents"])
