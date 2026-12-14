"""Read a separately rebuilt P2.1 index. No network or production index writes."""

from hashlib import sha256
import os
from pathlib import Path

import pytest

from knowledge.graph.build import load_sources
from knowledge.graph.features import STATIC_PATTERN
from knowledge.graph.graph import load_knowledge_graph
from knowledge.rag.index_pdfs import digest, read_passages
from knowledge.rag.pdf_rag import retrieve, retrieve_feature_passages


@pytest.mark.pdf
def test_w79_preliminary_passage_is_available_only_via_observation():
    import pymupdf

    configured = os.getenv("LUMI_TEST_P21_PDF_DIR")
    if not configured:
        pytest.skip("Requires separately rebuilt approved PDF index (LUMI_TEST_P21_PDF_DIR).")
    folder = Path(configured)
    manifest = load_sources()["pdf"]
    paper = next(doc for doc in manifest["documents"] if doc["id"] == "W79")
    path = folder / "papers" / paper["filename"]
    assert digest(path) == paper["sha256"]
    extracted = {p["id"]: p for p in read_passages(path, paper)}["PDF-W79-14-1"]
    assert extracted["page"] == 21 and extracted["printed"] == "21"
    assert sha256(extracted["body"].encode()).hexdigest() == (
        "a9093a469edbe8deb14aa174ed5fc3305024e5daf9f3400eb84ebe479e34a9ef"
    )
    assert extracted["cards"] == ["W79-10"]
    with pymupdf.open(path) as pdf:
        normalized_page = " ".join(pdf[20].get_text().split())
    individual_variation = "Patients have very different curves."
    # The approved extraction ends at the next numbered finding. The card still carries its limitation.
    assert individual_variation in normalized_page and individual_variation not in extracted["body"]
    assert manifest["passage_metadata"]["PDF-W79-14"]["rules"] == []
    graph = load_knowledge_graph()
    reasons = graph.feature_evidence(STATIC_PATTERN, ["pattern_area"])
    question = "Study 9 preliminary results and pattern size"
    feature = retrieve_feature_passages(folder, question, reasons, limit=10)
    hit = next(p for p in feature["hits"] if p["id"] == extracted["id"])
    assert hit["body"] == extracted["body"]
    assert hit["paths"] == [{"feature_id": "pattern_area", "risk_reason_id": "RR-O07-5",
                             "card_id": "W79-10", "role": "support"}]
    card = next(c for c in reasons[0]["reason"]["claims"] if c["id"] == "W79-10")
    assert "예비 결과" in card["limit"] and "환자마다 곡선이 매우 다르다" in card["limit"]
    traditional = retrieve(folder, question, [STATIC_PATTERN], graph.research())
    assert all(p["id"] != hit["id"] for p in traditional["hits"])
    assert not graph.research().passage_paths(graph.research().walk_rules([STATIC_PATTERN]), [extracted])
