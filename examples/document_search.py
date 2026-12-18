"""Run local help-center search and assemble context for a RAG prompt."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from bindings.python.vector_db_cli import VectorDB


STORAGE = 1
ACCOUNT = 2


@dataclass(frozen=True, slots=True)
class Article:
    title: str
    passage: str
    tag: int


ARTICLES = {
    101: Article("Restore a database backup",
                 "Restore a database backup from a snapshot and replay the transaction log.",
                 STORAGE),
    102: Article("Configure backup retention",
                 "Configure backup retention to control how long automatic backups are kept.",
                 STORAGE),
    201: Article("Reset your password",
                 "Reset your password using the link sent to your account email address.",
                 ACCOUNT),
    202: Article("Set up two-factor authentication",
                 "Enable two-factor authentication on your account using an authenticator app.",
                 ACCOUNT),
}


def embed(text: str, vocabulary: Sequence[str]) -> list[float]:
    """Build a normalized word-count vector using the shared demo vocabulary."""
    counts = Counter(re.findall(r"\w+", text.lower()))
    values = [counts[word] for word in vocabulary]
    norm = math.hypot(*values)
    if norm == 0:
        raise ValueError("The text has no words in the example vocabulary.")
    return [value / norm for value in values]


def main() -> None:
    texts = {id: f"{article.title} {article.passage}" for id, article in ARTICLES.items()}
    vocabulary = sorted(set(re.findall(r"\w+", " ".join(texts.values()).lower())))

    with TemporaryDirectory(prefix="vector-db-help-center-") as workspace:
        db = VectorDB(Path(workspace) / "articles.vdb")
        db.create(dimensions=len(vocabulary))
        for id, article in ARTICLES.items():
            db.add(id, embed(texts[id], vocabulary), tag=article.tag)

        questions = ["How do I restore a database backup?", "How do I configure backup retention?"]
        results = db.search_many(
            (embed(question, vocabulary) for question in questions), k=1, tag=STORAGE
        )
        print("Help-center search")
        for question, hits in zip(questions, results, strict=True):
            print(question)
            for hit in hits:
                print(f"  [{hit.id}] {ARTICLES[hit.id].title}")

        question = "How do I reset my password?"
        hits = db.search(embed(question, vocabulary), k=1, tag=ACCOUNT)
        context = "\n".join(f"[{hit.id}] {ARTICLES[hit.id].passage}" for hit in hits)
        print(f"\nRAG context\nQuestion: {question}\nSource passages:\n{context}")


if __name__ == "__main__":
    main()
