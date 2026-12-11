"""CPU-only multilingual retrieval of verified PDF passages for scene chat."""

import os
import re
import sqlite3
import sys
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np

from knowledge.graph.research_graph import load_research_graph

MODEL_REV = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
INDEX_VERSION = "pdf-e5-v2:" + MODEL_REV


def index_directory(service_directory):
    configured = os.getenv("LUMI_PDF_RAG_DIR")
    return Path(configured).expanduser().resolve() if configured else service_directory / "pdf_rag"


class Encoder:
    def __init__(self, assets):
        # A portable installation may keep the optional CPU wheels next to the index.
        packages = str(assets.parent / "packages")
        if Path(packages).is_dir() and packages not in sys.path:
            sys.path.append(packages)
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(assets / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.session = ort.InferenceSession(str(assets / "model_quantized.onnx"), opts,
                                           providers=["CPUExecutionProvider"])
        self.names = {i.name for i in self.session.get_inputs()}

    def encode(self, texts, prefix):
        encodings = self.tokenizer.encode_batch([prefix + t for t in texts])
        ids = np.array([e.ids for e in encodings], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.names:
            feed["token_type_ids"] = np.zeros_like(ids)
        hidden = self.session.run(None, feed)[0]
        pooled = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1)[:, None]
        return (pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).astype("<f4")


@lru_cache(maxsize=2)
def cached_encoder(assets):
    return Encoder(assets)


# Serialize first loads and small CPU inference batches across concurrent chat requests.
_model_lock = Lock()


def retrieve(directory, question, labels, graph=None, *, card_id=None, exclude_ids=()):
    path = Path(directory) / "evidence.sqlite3"
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            version = conn.execute("SELECT version FROM metadata").fetchone()
            if not version or version[0] != INDEX_VERSION:
                return None
            topics = list(conn.execute("SELECT label, vector FROM topics ORDER BY label"))
            passages = list(conn.execute("SELECT * FROM passages ORDER BY id"))
        with _model_lock:
            try:
                encoder = cached_encoder(path.parent / "assets")
                query = encoder.encode([question], "query: ")[0]
            except Exception:
                # Rust tokenizer and native ONNX bindings use different exception classes.
                return None
    except (ImportError, OSError, ValueError, RuntimeError, sqlite3.Error):
        return None

    def score(row):
        return float(np.dot(query, np.frombuffer(row["vector"], dtype="<f4")))

    if not labels:
        candidates = topics
        red = re.search("붉|빨간|빨강|빨갛|적색|새빨", question)
        flashing = re.search("깜빡|깜박|번쩍|반짝|점멸|플래시", question)
        if red and flashing:
            # An extended event requires evidence of duration as well as color.
            extended = re.search(r"오래|오랫|계속|내내|한참|지속|연장|동안|끊임|이어|길게|몇\s*초", question)
            label = "적색 연장" if extended else "적색 플래시"
            candidates = [t for t in topics if t["label"] == label]
        ranked = sorted(((score(t), t["label"]) for t in candidates), reverse=True)
        if not ranked or ranked[0][0] < 0.82:
            return {"topic": None, "hits": []}
        ambiguous = len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.002
        shared_area = not red and re.search("면적|한구석|가장자리|화면 일부|일부분", question)
        if not ambiguous and not shared_area:
            labels = [ranked[0][1]]
    graph = graph if graph is not None else load_research_graph()
    walks = list(graph.walk_rules(labels or graph.rules))
    paths = graph.passage_paths(walks, passages)
    if card_id is not None:
        paths = {pid: [link for link in links if link["card_id"] == card_id]
                 for pid, links in paths.items() if pid not in exclude_ids}
    # Only passages reached by these edges are scored, even with an older index.
    ranked_hits = sorted((dict(p) for p in passages if paths.get(p["id"])), key=score, reverse=True)
    # Give each terminal comparison/component a chance to contribute its own passage.
    branches = [(topic, path) for topic, path in walks
                if not graph.rules_by_id[path[-1]].get("components")]
    picked = {}
    if labels and card_id is None:
        for topic, path in branches:
            first = next((p for p in ranked_hits if p["id"] not in picked and any(
                link["topic"] == topic and link["rule_ids"] == list(path)
                for link in paths[p["id"]]
            )), None)
            if first:
                picked[first["id"]] = first
    limit = 1 if card_id is not None else max(3, len(branches)) if labels else 3
    for p in ranked_hits:
        if len(picked) >= limit:
            break
        picked.setdefault(p["id"], p)
    hits = [p for p in ranked_hits if p["id"] in picked]
    for p in hits:
        del p["vector"]
        p["paths"] = paths[p["id"]]
    return {"topic": labels[0] if labels else None, "hits": hits}
