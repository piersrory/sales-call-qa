"""The RAG kit, part 1: put a domain pack's reference documents into Postgres, ready to search.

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

The embedding client reads OPENAI_API_KEY, and OPENAI_BASE_URL if it's set, so the same
code runs through OpenRouter (there, also set EMBEDDING_MODEL=openai/text-embedding-3-small).
"""

import argparse
import asyncio
import logging
import os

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
