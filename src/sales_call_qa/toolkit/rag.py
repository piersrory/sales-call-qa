"""The RAG kit: put a domain pack's reference documents into Postgres, then search them.

Ingest:

1. The pack supplies its documents already split into sections. For policy wordings that's
   one clause each, so a search result is a clause a verdict can cite.
2. Haiku writes one sentence placing each section in its document. This is contextual
   retrieval: "Only accidental death is covered in the first 12 months" doesn't say which
   product or which question it answers, and the sentence does.
3. The sentence and the section are embedded together: text-embedding-3-small turns them
   into 1,536 numbers, and texts with similar meanings get similar numbers.
4. Each section is stored with its embedding, a keyword index, and the metadata searches
   filter on: scope (the market), version and the dates it was in force.

    docker exec -i qa-postgres psql -U postgres < sql/documents.sql   # once: makes the table
    uv run ingest-documents                                           # re-running replaces the pack's rows

Search (hybrid, filtered by date):

1. Only sections in force on the date of sale, in the right scope, are searched at all.
2. Postgres ranks them two ways: by meaning (closest embeddings) and by keywords.
3. fuse() merges the two rankings, so a section near the top of both wins.

    uv run search-documents "Am I covered if I die of a heart attack in month 3?" --scope AU --on 2026-10-15

The embedding client reads OPENAI_API_KEY, and OPENAI_BASE_URL if it's set, so the same
code runs through OpenRouter (there, also set EMBEDDING_MODEL=openai/text-embedding-3-small).
"""

import argparse
import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import date

import anthropic
import openai
import psycopg
from dotenv import load_dotenv

from sales_call_qa.toolkit.pack import REPO_ROOT, Section, load_pack

log = logging.getLogger(__name__)

CONTEXT_MODEL = "claude-haiku-5-5"
EMBEDDING_DIMENSIONS = 1536  # must match vector(1536) in sql/documents.sql
CONCURRENCY = 8

CONTEXT_PROMPT = """You help a search engine find the right section of a document. You're \
given a whole document and one section of it. Write one sentence that places the section \
in the document: name the document, and say what question the section answers. Reply with \
the sentence only."""


def embedding_model() -> str:
    return os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small")


def database_url() -> str:
    # The local Docker database by default, as in pipeline.py
    return os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/postgres")


def section_text(section: Section) -> str:
    return f"{section.number}. {section.title}\n{section.text}"


def embedding_text(section: Section, context: str) -> str:
    """What gets embedded: the context sentence first, then the section itself."""
    return f"{context}\n\n{section_text(section)}"


async def write_contexts(sections: list[Section]) -> list[str]:
    """One context sentence per section, in the same order as the sections."""
    documents: dict[tuple[str, int], list[str]] = {}
    for s in sections:
        documents.setdefault((s.scope, s.version), []).append(section_text(s))

    limit = asyncio.Semaphore(CONCURRENCY)
    async with anthropic.AsyncAnthropic(max_retries=5) as client:

        async def situate(section: Section) -> str:
            document = "\n\n".join(documents[(section.scope, section.version)])
            async with limit:
                response = await client.messages.create(
                    model=CONTEXT_MODEL,
                    max_tokens=200,
                    system=CONTEXT_PROMPT,
                    messages=[{
                        "role": "user",
                        "content": f"<document>\n{section.document} ({section.scope})\n\n{document}\n</document>\n\n"
                        f"<section>\n{section_text(section)}\n</section>",
                    }],
                )
            return response.content[0].text.strip()

        return await asyncio.gather(*(situate(s) for s in sections))


def embed(texts: list[str]) -> list[list[float]]:
    """One vector per text, in the same order, from one request (the API takes up to 2,048)."""
    client = openai.OpenAI(max_retries=5)
    response = client.embeddings.create(model=embedding_model(), input=texts)
    vectors = [item.embedding for item in response.data]
    # A valid response isn't enough: a different model or provider could return another size
    if len(vectors) != len(texts) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
        raise ValueError(f"expected {len(texts)} vectors of {EMBEDDING_DIMENSIONS} numbers from {embedding_model()}")
    return vectors


def to_vector(numbers: list[float]) -> str:
    """pgvector's text form, '[0.1,0.2,...]', so no extra Python package is needed."""
    return "[" + ",".join(map(str, numbers)) + "]"


def store(pack: str, sections: list[Section], contexts: list[str], vectors: list[list[float]]) -> None:
    """Replace the pack's rows. One transaction, so a failure leaves the old rows in place."""
    rows = [
        (pack, s.scope, s.document, s.version, s.effective_from, s.effective_to,
         s.number, s.title, s.text, context, to_vector(vector))
        for s, context, vector in zip(sections, contexts, vectors, strict=True)
    ]
    with psycopg.connect(database_url()) as conn:  # commits when the block ends
        conn.execute("DELETE FROM document_sections WHERE pack = %s", (pack,))
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO document_sections (pack, scope, document, version, effective_from,
                       effective_to, number, title, body, context, embedding)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)""",
                rows,
            )


RRF_K = 50  # damps the gap between ranks: 1st scores 1/51, 2nd 1/52, so one list can't dominate
POOL = 20  # how many sections each ranking contributes before they're merged

# Only sections of this pack and scope that were in force on the date. The filter runs
# before ranking, so a superseded version never competes for a place in the results.
IN_FORCE = """pack = %(pack)s AND scope = %(scope)s
    AND effective_from <= %(on)s AND (effective_to IS NULL OR %(on)s < effective_to)"""

# <=> is pgvector's cosine distance: 0 means the same direction, so same meaning
BY_MEANING = f"""SELECT id FROM document_sections
    WHERE {IN_FORCE}
    ORDER BY embedding <=> %(vector)s::vector
    LIMIT %(pool)s"""

# The question's words joined with OR (|), not AND: a question rarely uses every word a
# clause does. ts_rank_cd then ranks sections matching more of them, closer together, higher.
BY_KEYWORD = f"""SELECT id FROM document_sections,
        to_tsquery('english', replace(plainto_tsquery('english', %(question)s)::text, '&', '|')) AS query
    WHERE {IN_FORCE} AND keywords @@ query
    ORDER BY ts_rank_cd(keywords, query) DESC
    LIMIT %(pool)s"""


@dataclass(frozen=True)
class Hit:
    """One search result, with how each ranking placed it (None: not in that ranking)."""

    id: int
    section: Section
    context: str
    score: float
    meaning_rank: int | None
    keyword_rank: int | None


def fuse(*rankings: list[int], k: int = RRF_K) -> dict[int, float]:
    """Reciprocal rank fusion. Each ranking gives an item 1 / (k + its rank), and an item's
    scores add up across rankings, so one near the top of both beats one top of only one.
    It uses ranks, not raw scores, because cosine distances and keyword scores aren't on
    the same scale."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0) + 1 / (k + rank)
    return scores


def rankings(
    conn: psycopg.Connection, question: str, vector: list[float], scope: str, on: date, pack: str
) -> tuple[list[int], list[int]]:
    """Section ids in force on the date, best first: by meaning, and by keywords."""
    params = {"pack": pack, "scope": scope, "on": on, "question": question, "vector": to_vector(vector), "pool": POOL}
    by_meaning = [row[0] for row in conn.execute(BY_MEANING, params)]
    by_keyword = [row[0] for row in conn.execute(BY_KEYWORD, params)]
    return by_meaning, by_keyword


# The ways to search; a pack picks one (search_method), from evidence in evaluate-retrieval
METHODS = ("keywords", "meaning", "hybrid")


def ordered(by_meaning: list[int], by_keyword: list[int], method: str) -> list[int]:
    """Section ids best first, by one ranking or by the two fused."""
    if method == "meaning":
        return by_meaning
    if method == "keywords":
        return by_keyword
    scores = fuse(by_meaning, by_keyword)
    return sorted(scores, key=scores.get, reverse=True)


def search(
    question: str, scope: str, on: date, pack: str | None = None, method: str | None = None, limit: int = 5
) -> list[Hit]:
    """The sections that best answer the question, from the versions in force on the date.
    The method defaults to the pack's search_method."""
    domain = load_pack(pack)
    vector = embed([question])[0]
    with psycopg.connect(database_url()) as conn:
        by_meaning, by_keyword = rankings(conn, question, vector, scope, on, domain.name)
        top = ordered(by_meaning, by_keyword, method or domain.search_method)[:limit]
        scores = fuse(by_meaning, by_keyword)  # shown on every hit, whichever method ordered them
        rows = conn.execute(
            """SELECT id, scope, document, version, effective_from, effective_to, number, title, body, context
               FROM document_sections WHERE id = ANY(%s)""",
            (top,),
        ).fetchall()
    by_id = {row[0]: row for row in rows}
    hits = []
    for id_ in top:
        _, scope_, document, version, start, end, number, title, body, context = by_id[id_]
        hits.append(Hit(
            id=id_,
            section=Section(scope_, document, version, start, end, number, title, body),
            context=context,
            score=scores[id_],
            meaning_rank=by_meaning.index(id_) + 1 if id_ in by_meaning else None,
            keyword_rank=by_keyword.index(id_) + 1 if id_ in by_keyword else None,
        ))
    return hits


def search_main() -> None:
    parser = argparse.ArgumentParser(description="Search a domain pack's documents, as the assessor will.")
    parser.add_argument("question")
    parser.add_argument("--scope", required=True, help="what the documents apply to, e.g. a market: AU")
    parser.add_argument("--on", type=date.fromisoformat, default=date.today(), help="the date of sale (default: today)")
    parser.add_argument("--method", choices=METHODS, help="how to search (default: the pack's search_method)")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    load_dotenv(REPO_ROOT / ".env")

    hits = search(args.question, args.scope, args.on, method=args.method, limit=args.limit)
    for n, hit in enumerate(hits, start=1):
        s = hit.section
        print(
            f"{n}. {s.scope} version {s.version}, clause {s.number} ({s.title})   score {hit.score:.4f}, "
            f"meaning #{hit.meaning_rank or '-'}, keywords #{hit.keyword_rank or '-'}"
        )
        print(f"   {s.text[:120]}...")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pack", help="the domain pack to ingest (default: DOMAIN_PACK, or life_sales)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    log.setLevel(logging.INFO)
    load_dotenv(REPO_ROOT / ".env")

    pack = load_pack(args.pack)
    sections = pack.documents()
    if not sections:
        log.error("%s has no documents to ingest", pack.name)
        return
    log.info("%s: %d sections, writing context sentences with %s", pack.name, len(sections), CONTEXT_MODEL)
    contexts = asyncio.run(write_contexts(sections))
    log.info("Embedding with %s", embedding_model())
    vectors = embed([embedding_text(s, c) for s, c in zip(sections, contexts, strict=True)])
    store(pack.name, sections, contexts, vectors)
    log.info("Stored %d sections in document_sections", len(sections))


if __name__ == "__main__":
    main()
